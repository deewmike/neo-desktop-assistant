import asyncio
import json
import logging
import os
import re
import time
from contextlib import aclosing
from datetime import datetime
from uuid import uuid4
from core.events import Event, EventType
from clipboard.tools import ClipboardDisplay, ClipboardTransform
from core import usage_monitor
from core.diagnostics import enabled, trace
from core.prompt_format import compact_instructions, compact_json
from core.router import DirectRouteParser, Route, has_followup_action, infer_route, terminal_action_plan
from core.tool_dispatcher import compact_dispatcher, resolve_dispatch
from core.tool_router import anchored_followup, classify_intent, select_tool_schemas, stored_name_request, unresolved_reference
from routines.conversation import routine_read_query
from timers.tools import timer_read_query
from core.visual_routing import standalone_visual, visual_schemas, visual_with_explanation, PROMPT as VISUAL_PROMPT
from providers.base_provider import TextDelta, ToolCall, ToolCalls, ProviderError


class Orchestrator:
    def __init__(self, bus, ai, tools, context, settings, *, use_dispatcher=False):
        self.bus, self.ai, self.tools, self.context, self.settings = bus, ai, tools, context, settings
        self.active = {}  # request_id -> (session_id, task)
        self.listener = None
        self.subscription = None
        self.logger = logging.getLogger('Orchestrator')
        self.use_dispatcher = use_dispatcher
        self.tool_instructions = ()
        self.timers = None
        self.clipboard = None
        self.finance = None
        self.timer_drafts = {}
        self.routines = None
        self.routine_drafts = {}
        self.routine_pending = {}
        self.usage_routes = {}
        self.usage_writer = usage_monitor.UsageWriter()

    async def start(self):
        if self.listener is not None:
            return
        self.subscription = self.bus.subscribe(EventType.USER_REQUEST, EventType.INTERRUPT)
        self.listener = asyncio.create_task(self._listen())
        self.usage_writer.start()

    async def _emit(self, kind, request_id, **payload):
        if kind == EventType.ROUTE_SELECTED:
            self.usage_routes[request_id] = payload.get('route', '-')
        await self.bus.publish(Event(kind, 'Orchestrator', payload, request_id))

    async def _listen(self):
        while True:
            event = await self.subscription.get()
            if event.type == EventType.INTERRUPT:
                if event.request_id in self.active:
                    self.active[event.request_id][1].cancel()
                continue
            request_id = event.request_id or str(uuid4())
            if request_id in self.active:
                continue  # Do not complete or corrupt an existing request on duplicate ID.
            text = event.payload.get('text')
            session = event.payload.get('session_id', 'default')
            if not isinstance(text, str) or not text.strip() or len(text)>16000 or not isinstance(session, str) or not session:
                await self._emit(EventType.LLM_COMPLETED, request_id, status='error', error='Richiesta non valida')
                continue
            if any(s == session for s, _ in self.active.values()):
                await self._emit(EventType.LLM_COMPLETED, request_id, status='error', error='Sessione occupata; interrompi o attendi')
                continue
            task = asyncio.create_task(self._run(request_id, session, text))
            self.active[request_id] = (session, task)
            # Give the task a chance to enter its try/finally before handling INTERRUPT.
            await asyncio.sleep(0)

    async def _run(self, rid, session, question):
        start = time.perf_counter()
        usage_token = usage_monitor.begin(rid, session)
        trace('request', request_id=rid, characters=len(question))
        first = None
        answer = []
        status, error = 'ok', None
        preferred = None
        tool_used = False
        seen_calls = set()
        completed = False
        clipboard_mode = False
        grounded_search = False
        research_unverified = 'Non ho potuto verificare il dato aggiornato con Gemini. Vuoi che cerchi sul web?'
        terminal_replies = []

        async def token(text, **payload):
            nonlocal first
            if not text:
                return
            if first is None:
                first = time.perf_counter()-start
            answer.append(text)
            await self._emit(EventType.LLM_TOKEN, rid, text=text, **payload)

        async def research_token(result):
            reply = result['local_reply']
            display = reply
            if result['sources']:
                display += '\n\nFonti\n' + '\n'.join(result['sources'])
            await token(display, speech_text=reply)

        try:
            async with asyncio.timeout(self.settings.request_timeout):
                clipboard_mode, clipboard_reply = (await self.clipboard.route(
                    question, session, rid, self.tools.schemas) if self.clipboard else (False, None))
                if isinstance(clipboard_reply, ClipboardTransform):
                    preferred = self.ai.primary.name
                    await self._emit(EventType.ROUTE_SELECTED, rid, route=Route.ACTION.value, provider=preferred)
                    parser = DirectRouteParser()
                    async with aclosing(self.ai.stream_primary(clipboard_reply.messages)) as stream:
                        async for _, delta in stream:
                            if not isinstance(delta, TextDelta):
                                raise ProviderError('Risposta sugli appunti non valida.')
                            await token(parser.feed(delta.text))
                    await token(parser.finish())
                    if not ''.join(answer).strip():
                        raise ProviderError('Risposta sugli appunti vuota.')
                    return
                if clipboard_reply:
                    preferred = 'local'
                    await self._emit(EventType.ROUTE_SELECTED, rid, route=Route.ACTION.value, provider=preferred)
                    if isinstance(clipboard_reply, ClipboardDisplay):
                        await token(clipboard_reply.text, speech_text=clipboard_reply.text, speech_verbatim=True)
                    else:
                        await token(clipboard_reply)
                    return
                if self.finance and not clipboard_mode:
                    finance_owned, plan = self.finance.classify(question)
                    if finance_owned:
                        preferred = 'local'
                        await self._emit(EventType.ROUTE_SELECTED, rid, route=Route.ACTION.value, provider=preferred)

                        async def on_cloud(provider):
                            nonlocal preferred
                            preferred = provider
                            await self._emit(EventType.ROUTE_SELECTED, rid, route=Route.ACTION.value, provider=preferred)

                        reply = await self.finance.execute(question, plan, self.tools, self.ai, rid, on_cloud)
                        await token(reply, speech_text=reply if self.finance.manager.voice else '')
                        return  # Private turn: no conversational context, tool payloads or memory commit.
                routine_mode = False
                if self.routines and not clipboard_mode:
                    pending = self.routine_pending.pop(session, None)
                    confirmed = bool(re.fullmatch(r"(?:s[ìi][, ]+)?confermo[.!]?", question.strip(), re.I))
                    if pending and confirmed and time.monotonic() - pending[1] < 120:
                        run_id = await self.routines.start(pending[0], confirmed=True)
                        preferred = 'local'
                        await self._emit(EventType.ROUTE_SELECTED, rid, route=Route.ACTION.value, provider=preferred)
                        await token('Routine avviata.')
                        self.context.commit(session, question, ''.join(answer))
                        return
                    match = await asyncio.to_thread(self.routines.match, question)
                    if match['kind'] == 'exact':
                        item = match['routine']
                        try:
                            await self.routines.start(item['id'])
                            reply = f"Routine «{item['name']}» avviata."
                        except ValueError as exc:
                            if str(exc) != 'Conferma necessaria': raise
                            self.routine_pending[session] = (item['id'], time.monotonic())
                            reply = f"Vuoi eseguire la routine «{item['name']}»? Rispondi confermo."
                        preferred = 'local'
                        await self._emit(EventType.ROUTE_SELECTED, rid, route=Route.ACTION.value, provider=preferred)
                        await token(reply)
                        self.context.commit(session, question, ''.join(answer))
                        return
                    if match['kind'] in {'approximate', 'ambiguous'}:
                        preferred = 'local'
                        if match['kind'] == 'approximate':
                            item = match['routine']
                            self.routine_pending[session] = (item['id'], time.monotonic())
                            reply = f"Vuoi eseguire la routine «{item['name']}»? Rispondi confermo."
                        else:
                            reply = 'Quale routine intendi: ' + ', '.join(x['name'] for x in match['routines']) + '?'
                        await self._emit(EventType.ROUTE_SELECTED, rid, route=Route.ACTION.value, provider=preferred)
                        await token(reply)
                        self.context.commit(session, question, ''.join(answer))
                        return
                    routine_mode = bool(re.search(r"\broutine(?:s)?\b", question, re.I) or (confirmed and session in self.routine_drafts))
                # Only standalone requests about the local time bypass the LLM.
                # Other places, extra tasks and ambiguous follow-ups keep normal routing.
                local_clock = re.fullmatch(
                    r"(?:neo[, ]+)?(?:che ore sono|che ora [èe]|mi dici che ore sono|dimmi che ore sono|sai che ore sono|che ore sono adesso|che ore sono ora|what time is it)(?:[.!?])?",
                    ' '.join(question.casefold().strip().split()))
                if local_clock:
                    preferred = 'local'
                    await self._emit(EventType.ROUTE_SELECTED, rid, route=Route.ACTION.value, provider=preferred)
                    await token(f"Sono le {datetime.now().astimezone():%H:%M}.")
                    self.context.commit(session, question, ''.join(answer))
                    return
                calendar_clarification = getattr(self.tools, 'calendar_clarification', None)
                if calendar_clarification and not clipboard_mode:
                    question, clarification = calendar_clarification(question, session)
                    if clarification:
                        preferred = 'local'
                        await self._emit(EventType.ROUTE_SELECTED, rid, route=Route.ACTION.value, provider=preferred)
                        await token(clarification)
                        return
                read_tool = None
                if not clipboard_mode:
                    if self.timers and timer_read_query(question) is not None:
                        read_tool = 'timer_list'
                    elif self.routines and routine_read_query(question):
                        read_tool = 'routine_list'
                if read_tool in self.tools.tools:
                    preferred = 'local'
                    await self._emit(EventType.ROUTE_SELECTED, rid, route=Route.ACTION.value, provider=preferred)
                    await self._emit(EventType.TOOL_REQUEST, rid, name=read_tool, tool_call_id=rid)
                    result = await self.tools.execute(ToolCall(rid, read_tool, '{}'), rid, session_id=session, user_text=question)
                    await self._emit(EventType.TOOL_RESULT, rid, name=read_tool, tool_call_id=rid, result=result)
                    await token(result.get('local_reply') or result.get('error') or 'Non sono riuscita a recuperare l’elenco.')
                    self.context.commit(session, question, ''.join(answer))
                    return
                local_day_query = getattr(self.tools, 'local_day_query', None)
                if local_day_query and not (routine_mode or clipboard_mode):
                    if result := await local_day_query(question):
                        preferred = 'local'
                        await self._emit(EventType.ROUTE_SELECTED, rid, route=Route.ACTION.value, provider=preferred)
                        await token(result['local_reply'])
                        self.context.commit(session, question, ''.join(answer))
                        return
                # Duration-based reminders can use timers; dated reminders must
                # retain agenda tools. Ambiguous requests keep both catalogs.
                timer_noun = bool(re.search(r'\b(?:timer|cronometro)\b', question, re.I))
                relative_duration = bool(re.search(r'\b(?:tra|fra|per|di)\s+(?:un[ao]?|\d+|mezz[ao]|due|tre|quattro|cinque|dieci|venti|trenta|sessanta)\s+(?:second[oi]|minut[oi]|or[ae])\b', question, re.I))
                timer_mode = bool(self.timers and (timer_noun or relative_duration or (session in self.timer_drafts and re.fullmatch(r'(?:s[ìi][, ]+)?confermo[.!]?', question.strip(), re.I))))
                reminder_ambiguous = bool(self.timers and not timer_mode and re.search(r'\b(?:promemoria|ricordami|avvisami)\b', question, re.I))
                catalog = [schema for schema in self.tools.schemas()
                           if not schema['function']['name'].startswith('finance_')]
                clipboard_catalog = self.clipboard.schemas(catalog, question) if clipboard_mode else []
                if self.clipboard:
                    catalog = [s for s in catalog if s['function']['name'] not in self.clipboard.names]
                route_started = time.perf_counter()
                inferred, value = (infer_route(question) if not (routine_mode or timer_mode or clipboard_mode)
                                   else (None, None))
                recent = getattr(self.context, 'sessions', {}).get(session, ())
                if inferred is None and not (routine_mode or timer_mode or clipboard_mode) and unresolved_reference(question, recent):
                    inferred, value = Route.FAST, 'A cosa ti riferisci?'
                trace('router.lexical', request_id=rid, route=inferred.value if inferred else 'abstain',
                      elapsed_ms=round((time.perf_counter()-route_started) * 1000, 2))
                calendar_prompt = None if routine_mode or timer_mode or clipboard_mode else getattr(self.tools, 'calendar_lookup_prompt', lambda question: None)(question)
                visual_available = not (clipboard_mode or routine_mode or timer_mode or calendar_prompt)
                visual_only = visual_available and standalone_visual(question, self.tools)
                visual_explanation = visual_available and visual_with_explanation(question, self.tools)
                visual_scope = visual_only or visual_explanation
                compound = has_followup_action(question) or any(
                    mark in question.rstrip(' .!?') for mark in (';', '?', '!'))
                action_followup = compound or bool(re.search(r'\b(?:e poi|poi|dopodiché|e anche)\b', question, re.I))
                timer_followup = bool(re.search(
                    r'\b(?:scad\w*|suon[ae]|al termine|quando|azioni?|apri|chiudi|spegni|esegui|lancia)\b',
                    question, re.I))
                relative_reminder = relative_duration and bool(re.match(
                    r'^(?:(?:tra|fra)\s+(?:\w+\s+){1,4}ricordami\b|ricordami\b)', question, re.I)) and not re.search(
                    r'\b(?:oggi|domani|dopodomani|ogni|luned[ìi]|marted[ìi]|mercoled[ìi]|gioved[ìi]|venerd[ìi]|sabato|domenica|calendario|agenda)\b', question, re.I)
                timer_only = (timer_mode and (timer_noun or relative_reminder) and relative_duration and not
                              (action_followup or timer_followup or routine_mode or clipboard_mode))
                semantic = None
                if inferred is None and not (compound or calendar_prompt or visual_scope or routine_mode
                                             or timer_mode or reminder_ambiguous or clipboard_mode):
                    if anchored_followup(question, recent):
                        semantic = 'conversation'
                    elif stored_name_request(question) and 'search_memory' in self.tools.tools:
                        semantic = 'memory'
                    else:
                        semantic_started = time.perf_counter()
                        semantic = await asyncio.to_thread(classify_intent, question, catalog)
                        trace('router.semantic', request_id=rid, domain=semantic or 'abstain',
                              elapsed_ms=round((time.perf_counter()-semantic_started) * 1000, 2))
                    if semantic in {'research', 'research_explicit'}:
                        inferred, value = Route.RESEARCH, question
                    elif semantic in {'conversation', 'basic'}:
                        inferred = Route.FAST
                if inferred is Route.FAST and value:
                    preferred = 'local'
                    await self._emit(EventType.ROUTE_SELECTED, rid, route=inferred.value, provider=preferred)
                    await token(value)
                    self.context.commit(session, question, ''.join(answer))
                    return
                if inferred is Route.RESEARCH:
                    preferred = 'tavily' if semantic == 'research_explicit' else 'gemini'
                    await self._emit(EventType.ROUTE_SELECTED, rid, route=inferred.value, provider=preferred)
                    try:
                        result = await self.tools.research_answer(value, provider=preferred)
                    except (ProviderError, TimeoutError) as exc:
                        if preferred != 'gemini':
                            raise
                        self.logger.warning('Richiesta %s: Gemini Search non riuscita (%s)', rid,
                                            str(exc) if isinstance(exc, ProviderError) else 'timeout')
                        await token(research_unverified)
                        return
                    if result.get('research_provider') == 'tavily':
                        preferred = 'tavily'
                        await self._emit(EventType.ROUTE_SELECTED, rid, route=inferred.value, provider=preferred)
                    await research_token(result)
                    if preferred != 'gemini':
                        self.context.commit(session, question, ''.join(answer))
                    return
                selected_catalog = select_tool_schemas(catalog, None if compound else semantic)
                if semantic == 'memory' and stored_name_request(question):
                    selected_catalog = [schema for schema in selected_catalog if schema['function']['name'] == 'search_memory']
                if timer_mode or reminder_ambiguous:
                    if timer_only:
                        selected_catalog = [s for s in catalog if s['function']['name'] in
                                            {'timer_create', 'timer_list', 'timer_change', 'timer_clear'}]
                    else:
                        selected_catalog = [s for s in catalog if s['function']['name'].startswith(
                                            ('timer_', 'agenda_', 'desktop_', 'routine_'))]
                if routine_mode and not timer_mode:
                    selected_catalog = [schema for schema in catalog if schema['function']['name'].startswith('routine_')]
                plan = terminal_action_plan(question) if compound and not (routine_mode or clipboard_mode) else []
                if plan:
                    plan_names = {name for name, _ in plan}
                    plan_catalog = [schema for schema in selected_catalog if schema['function']['name'] in plan_names]
                    if len(plan_catalog) == len(plan):
                        selected_catalog = plan_catalog
                    else:
                        plan = []
                context_started = time.perf_counter()
                if clipboard_mode:
                    messages = self.clipboard.messages(question)
                elif calendar_prompt or visual_scope:
                    messages = [{'role':'system','content':compact_instructions(calendar_prompt or VISUAL_PROMPT)},
                                {'role':'user','content':question}]
                else:
                    prepare = getattr(self.context, "prepare_messages", None)
                    messages = await prepare(session, question) if prepare else self.context.messages(session, question)
                    if inferred is None and messages and messages[0]['role'] == 'system':
                        names = [schema['function']['name'] for schema in selected_catalog]
                        extra = [compact_instructions(instructions) for prefixes, instructions in self.tool_instructions
                                 if any(name.startswith(prefixes) for name in names)]
                        calendar_date_context = getattr(self.tools, 'calendar_date_context', None)
                        if calendar_date_context and any(name.startswith('agenda_') for name in names):
                            extra.append(calendar_date_context())
                        if extra:
                            messages[0] = dict(messages[0], content='\n'.join([messages[0]['content'], *extra]))
                trace('router.context', request_id=rid, elapsed_ms=round((time.perf_counter()-context_started) * 1000, 2))
                if (timer_mode or reminder_ambiguous) and not clipboard_mode:
                    from timers.tools import BINDING_PROMPT, PROMPT as TIMER_PROMPT
                    instructions = TIMER_PROMPT if timer_only or plan else TIMER_PROMPT + '\n' + BINDING_PROMPT
                    if plan:
                        instructions += '\nChiama le azioni nell’ordine richiesto. NEO conferma dopo l’ultimo esito.'
                    messages[0] = dict(messages[0], content=messages[0]['content'] + '\n' + compact_instructions(instructions))
                if routine_mode:
                    from routines.conversation import PROMPT
                    messages[0] = dict(messages[0], content=messages[0]['content'] + '\n' + compact_instructions(PROMPT))
                stream_fn = getattr(self.ai, 'stream_visual', self.ai.stream) if visual_scope else self.ai.stream
                dispatcher = None
                if self.use_dispatcher and not (clipboard_mode or calendar_prompt or visual_scope or timer_only) and inferred is None and selected_catalog:
                    dispatcher = compact_dispatcher(selected_catalog)
                    dispatch_actions = {schema['function']['name'] for schema in selected_catalog}
                correction_pending = False
                visual_explanation_ready = False
                for round_index in range(self.settings.max_tool_rounds+1):
                    parser = DirectRouteParser()
                    route_sent = False
                    raw_text = []
                    calls = []
                    gemini_parts = None
                    schemas = []
                    if round_index < self.settings.max_tool_rounds and not visual_explanation_ready:
                        if clipboard_mode:
                            schemas = clipboard_catalog
                        elif calendar_prompt:
                            schemas = [self.tools.tools['agenda_list'].schema()]
                        elif dispatcher:
                            schemas = [dispatcher]
                        elif visual_scope or inferred is None:
                            schemas = visual_schemas(self.tools) if visual_scope else selected_catalog
                    allowed = dispatch_actions if dispatcher and schemas else {schema['function']['name'] for schema in schemas}
                    if enabled():
                        trace('router.catalog', request_id=rid, round=round_index + 1,
                              mode='dispatch' if dispatcher and schemas else 'native', tools=sorted(allowed))
                    async with aclosing(stream_fn(messages, schemas, preferred=preferred)) as stream:
                        async for provider, delta in stream:
                            preferred = provider
                            if isinstance(delta, TextDelta):
                                raw_text.append(delta.text)
                                text = parser.feed(delta.text)
                                if parser.route and not route_sent and not tool_used:
                                    await self._emit(EventType.ROUTE_SELECTED, rid, route=parser.route.value, provider=provider)
                                    route_sent = True
                                await token(text)
                            elif isinstance(delta, ToolCalls):
                                calls.extend(delta.calls)
                                gemini_parts = delta.gemini_parts
                    remainder = parser.finish()
                    if remainder:
                        if not route_sent and not tool_used and not calls:
                            await self._emit(EventType.ROUTE_SELECTED, rid, route=parser.route.value, provider=preferred)
                        await token(remainder)
                    if not calls:
                        if not ''.join(raw_text).strip() or not answer:
                            raise ProviderError('Risposta senza contenuto')
                        completed = True
                        break
                    if round_index >= self.settings.max_tool_rounds:
                        raise ProviderError('Limite dei cicli di tool calling raggiunto')
                    if len(calls)>8 or any(c.id in seen_calls for c in calls) or len({c.id for c in calls}) != len(calls):
                        raise ProviderError('Tool call duplicate o troppe tool call')
                    wire_calls = calls
                    seen_calls.update(c.id for c in calls)
                    tool_used = True
                    assistant = {'role':'assistant','content':''.join(raw_text) or None,
                                 'tool_calls':[c.as_message() for c in wire_calls]}
                    if gemini_parts is not None:
                        assistant['_gemini_parts'] = gemini_parts
                    messages.append(assistant)
                    resolved_calls = []
                    for wire_call in wire_calls:
                        try:
                            call = resolve_dispatch(wire_call, allowed) if dispatcher else wire_call
                        except ProviderError as exc:
                            trace('tool.rejected', request_id=rid, round=round_index + 1, reason='dispatch')
                            if correction_pending and len(wire_calls) == 1:
                                raise ProviderError('Dispatcher: argomenti non validi anche dopo la correzione') from exc
                            self.logger.warning('Richiesta %s: chiamata allo strumento non valida nel ciclo %d; richiesta una correzione al modello', rid, round_index + 1)
                            messages.append({'role':'tool', 'tool_call_id':wire_call.id, 'content':
                                             compact_json({'ok':False, 'error':str(exc)})})
                            continue
                        resolved_calls.append(call)
                        direct_research = (len(wire_calls) == 1 and call.name == 'search_web'
                                           and call.name in allowed and not has_followup_action(question))
                        search_provider = None
                        if call.name == 'search_web' and call.name in allowed:
                            if compound and semantic is None:
                                semantic = await asyncio.to_thread(classify_intent, question, catalog)
                            search_provider = 'tavily' if semantic == 'research_explicit' else 'gemini'
                        if direct_research:
                            preferred = search_provider
                            grounded_search = preferred == 'gemini'
                        route = self.tools.route_for(call.name)
                        if route:
                            await self._emit(EventType.ROUTE_SELECTED, rid, route=route.value, provider=preferred)
                        await self._emit(EventType.TOOL_REQUEST, rid, name=call.name, tool_call_id=call.id)
                        tool_started = time.perf_counter()
                        matches_plan = True
                        if plan:
                            try:
                                args = json.loads(call.arguments)
                            except ValueError:
                                args = None
                            matches_plan = bool(isinstance(args, dict) and len(terminal_replies) < len(plan)
                                                and call.name == plan[len(terminal_replies)][0]
                                                and all(str(args.get(key, '')).casefold() == str(value)
                                                        for key, value in plan[len(terminal_replies)][1].items()))
                        if not matches_plan:
                            result = {'ok': False, 'error': 'Rispetta l’ordine e i parametri delle azioni richieste.'}
                        elif call.name not in allowed:
                            result = {'ok':False,'error':'Strumento non disponibile per questa richiesta'}
                        elif preferred == 'ollama' and call.name == 'delegate_deep':
                            result = {'ok':False,'error':'Specialista cloud non disponibile in fallback; rispondi localmente nei tuoi limiti'}
                        elif search_provider:
                            result = await self.tools.execute(
                                call, rid, session_id=session, user_text=question,
                                direct_research=direct_research, research_provider=search_provider)
                            if result.get('research_provider') == 'tavily':
                                preferred = 'tavily'
                                await self._emit(EventType.ROUTE_SELECTED, rid, route=Route.RESEARCH.value, provider=preferred)
                            if search_provider == 'gemini' and not result.get('ok'):
                                result['error'] = research_unverified
                        else:
                            result = await self.tools.execute(call, rid, session_id=session, user_text=question)
                        trace('tool.result', request_id=rid, tool=call.name if call.name in allowed else 'unadvertised',
                              ok=result.get('ok', False), elapsed_ms=round((time.perf_counter()-tool_started) * 1000, 2))
                        event_result = {'ok': result.get('ok', False)} if clipboard_mode else result
                        await self._emit(EventType.TOOL_RESULT, rid, name=call.name,
                                         tool_call_id=call.id, result=event_result)
                        if plan and result.get('ok') and result.get('local_reply'):
                            terminal_replies.append(result['local_reply'])
                        if visual_explanation and call.name == 'render_visual' and result.get('ok'):
                            visual_explanation_ready = True
                        if result.get('deadline_clarification'):
                            await token(result['deadline_clarification'])
                            return
                        if call.name == 'search_web' and result.get('grounded'):
                            grounded_search = True
                            if answer:
                                await token('\n', speech_text='')
                            await research_token(result)
                            await token('\n', speech_text='')
                            result = {'ok': True, 'displayed_to_user': True,
                                      'message': 'La ricerca e le fonti sono già visibili. Prosegui con eventuali altre azioni esplicite.'}
                        if clipboard_mode and call.name == 'get_clipboard' and 'local_reply' in result:
                            if answer and not answer[-1].endswith('\n'):
                                await token('\n', speech_text='')
                            await token(result['local_reply'], speech_text=result['local_reply'], speech_verbatim=True)
                            # Never put even an unsuccessful local clipboard reply in the provider history.
                            if len(wire_calls) == 1:
                                completed = True
                                break
                            result = {'ok': result['ok'], 'displayed_locally': True}
                        if isinstance(result, dict) and result.get('ok') is False:
                            tool_label = call.name if call.name in allowed else 'non disponibile'
                            self.logger.warning('Richiesta %s: strumento %s fallito nel ciclo %d',
                                                rid, tool_label, round_index + 1)
                        messages.append({'role':'tool','tool_call_id':call.id,'content':compact_json(result)})
                    if completed:
                        break
                    if plan and len(terminal_replies) == len(plan):
                        await token((' ' if answer and not answer[-1].endswith((' ', '\n')) else '') + ' '.join(terminal_replies))
                        completed = True
                        break
                    if len(resolved_calls) != len(wire_calls):
                        correction_pending = not resolved_calls
                        continue
                    correction_pending = False
                    calls = resolved_calls
                    if direct_research:
                        if not result.get('ok'):
                            if preferred != 'gemini':
                                raise ProviderError(result['error'])
                            await token(research_unverified)
                            completed = True
                            break
                        if answer and not answer[-1].endswith((' ', '\n')):
                            await token(' ')
                        await research_token(result)
                        completed = True
                        break
                    if (dispatcher and len(calls) == 1 and calls[0].name == 'get_current_time'
                            and isinstance(result, dict) and result.get('ok')):
                        now = datetime.fromisoformat(result['datetime'])
                        await token(f"Sono le {now:%H:%M} ({result['timezone']}).")
                        completed = True
                        break
                    if (len(calls) == 1 and calls[0].name == 'agenda_create'
                            and isinstance(result, dict) and result.get('ok') and result.get('local_reply')):
                        await token(result['local_reply'])
                        completed = True
                        break
                    if len(calls) == 1 and calls[0].name in allowed and not action_followup:
                        name = calls[0].name
                        reply = None
                        if calendar_prompt and name == 'agenda_list' and result.get('ok'):
                            reply = result.get('local_reply') if result.get('items') else 'Non risultano impegni nel periodo richiesto.'
                        if visual_only and name == 'render_visual' and result.get('ok'):
                            reply = result.get('local_reply')
                        if name == 'desktop_list_folder' and result.get('ok') and re.fullmatch(
                                r'(?:fammi vedere cosa c[’\']è|elenca (?:i )?file|mostrami (?:i )?file) (?:in|nella) (?:cartella )?[\w /.-]{1,120}[!? .]*', question.strip(), re.I):
                            reply = result.get('local_reply')
                        if name == 'desktop_open_app' or (name == 'timer_create' and not (timer_followup or routine_mode)):
                            reply = result.get('local_reply') if result.get('ok') else result.get('error')
                            if not reply:
                                reply = ('L’agente desktop non ha confermato l’avvio.' if name == 'desktop_open_app'
                                         else 'Non ho potuto confermare l’avvio del timer.')
                        if reply:
                            if answer and not answer[-1].endswith((' ', '\n')):
                                reply = ' ' + reply
                            await token(reply)
                            completed = True
                            break
                    # Tools with a complete local reply can finish a single-tool turn.
                    if len(calls) == 1 and calls[0].name in {'show_model','show_scene','agenda_free_days'} and calls[0].name in allowed:
                        reply = result.get('local_reply') if isinstance(result, dict) else None
                        if not isinstance(reply, str) or not reply.strip():
                            reply = {
                                'show_model': 'Non sono riuscita a preparare il modello nel visualizzatore.',
                                'show_scene': 'Non sono riuscita a preparare la scena nel visualizzatore.',
                                'agenda_free_days': 'Non sono riuscita a verificare le giornate libere nel calendario.',
                            }[calls[0].name]
                        if answer and not answer[-1].endswith((' ', '\n')):
                            reply = ' ' + reply
                        await token(reply)
                        self.logger.info('%s: risposta locale, nessuna ulteriore chiamata LLM', calls[0].name)
                        completed = True
                        break
                if completed and not clipboard_mode and not grounded_search:
                    self.context.commit(session, question, ''.join(answer))
        except asyncio.CancelledError:
            status = 'cancelled'
        except Exception as exc:
            status = 'error'
            if terminal_replies and not completed:
                await token((' ' if answer and not answer[-1].endswith((' ', '\n')) else '') + ' '.join(terminal_replies))
            error = str(exc) if isinstance(exc, ProviderError) else ('Timeout richiesta' if isinstance(exc, TimeoutError) else type(exc).__name__)
            self.logger.warning('Richiesta %s: %s', rid, error)
            await self._emit(EventType.ERROR, rid, error=error)
        finally:
            if clipboard_mode:
                self.clipboard.finish(session, rid, ''.join(answer) if status == 'ok' else '')
            # Release the session before publishing completion to allow the next turn immediately.
            self.active.pop(rid, None)
            usage, report = usage_monitor.summarize(usage_token)
            route = self.usage_routes.pop(rid, '-')
            path = os.getenv('NEO_USAGE_DB', 'data/usage.sqlite3')
            elapsed = time.perf_counter()-start
            trace('request.complete', request_id=rid, route=route, provider=preferred or '-',
                  status=status, elapsed_ms=round(elapsed * 1000, 1))
            await self._emit(EventType.LLM_COMPLETED, rid, status=status, error=error,
                             ttft=first, elapsed=elapsed, provider=preferred, text=''.join(answer), usage=usage)
            if report is not None:
                if self.usage_writer.task is not None:
                    self.usage_writer.submit(report, route, path)
                else:
                    await asyncio.to_thread(usage_monitor.persist, report, route, path)

    async def stop(self):
        if self.listener:
            self.listener.cancel()
            await asyncio.gather(self.listener, return_exceptions=True)
            self.bus.unsubscribe(self.subscription)
            self.listener = None
        tasks = [task for _, task in self.active.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.active.clear()
        await self.usage_writer.stop()
