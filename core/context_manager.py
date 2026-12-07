from collections import defaultdict, deque
from config.prompts import SYSTEM_PROMPT
from core.prompt_format import compact_instructions


class ContextManager:
    def __init__(self, max_turns=10):
        self.sessions = defaultdict(lambda: deque(maxlen=max_turns))

    def messages(self, session_id, question):
        result = [{'role':'system', 'content':compact_instructions(SYSTEM_PROMPT)}]
        for user, assistant in self.sessions[session_id]:
            result.extend([{'role':'user','content':user}, {'role':'assistant','content':assistant}])
        result.append({'role':'user','content':question})
        return result

    def commit(self, session_id, question, answer):
        self.sessions[session_id].append((question, answer))

    def reset(self, session_id='cli'):
        self.sessions.pop(session_id, None)
