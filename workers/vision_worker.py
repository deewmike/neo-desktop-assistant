import queue
import signal
import threading
import time

from vision.camera import LatestFrame, capture_frames
from vision.detectors import (HandObservation, create_hand_detector, create_face_detector,
                              image_from_frame, recognize, detect_faces)
from vision.gesture_filter import GestureFilter
from vision.presence_manager import PresenceManager
from vision.events import VisionEventType


def vision_worker(stop_event, output, settings):
    """Supervisor child: capture, hand and face threads; HighGUI on child main thread."""
    from core.events import Event, EventType
    # Ctrl+C is handled by the parent supervisor, not by each vision thread.
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGINT, signal.SIG_IGN)
    local_stop = threading.Event()
    frames = LatestFrame()
    lock = threading.Lock()
    failures = queue.Queue()
    ready = {'hand': threading.Event(), 'face': threading.Event()}
    snapshot = {'hand': HandObservation(), 'state':'NO_HAND', 'boxes':(), 'presence':'UNKNOWN',
                'hand_fps':0., 'face_fps':0., 'hand_stamp':0., 'face_stamp':0.}
    threads = []
    preview_open = False

    def emit(kind, payload=None):
        output.put(Event(kind, 'VISION', payload or {}))

    def guarded(fn):
        try:
            fn()
        except Exception as exc:
            failures.put(f'{threading.current_thread().name}: {type(exc).__name__}: {exc}')
            local_stop.set()

    def hand_loop():
        filt = GestureFilter(settings.confidence, settings.hold, settings.release, settings.cooldown)
        last_id, last_ms, last_t = 0, -1, None
        previous = None
        with create_hand_detector(settings) as detector:
            ready['hand'].set()
            while not local_stop.is_set():
                item = frames.get(last_id)
                if item is None: continue
                last_id, stamp, frame = item
                ms = max(last_ms+1, int(stamp*1000)); last_ms = ms
                obs = recognize(detector, image_from_frame(frame), ms)
                update = filt.update(stamp, obs.gesture, obs.confidence, obs.detected, obs.hand)
                key = (update.state, obs.gesture, obs.hand, obs.detected)
                payload = {'state':update.state,'gesture':obs.gesture,'hand':obs.hand,'confidence':obs.confidence,'detected':obs.detected}
                with lock:
                    snapshot.update(hand=obs, state=update.state, hand_stamp=stamp,
                                    hand_fps=0. if last_t is None else 1/max(.001, stamp-last_t))
                last_t = stamp
                if key != previous:
                    emit(VisionEventType.HAND_STATE, payload); previous = key
                if update.confirmed and time.monotonic()-stamp < .5:
                    emit(EventType.GESTURE_DETECTED, {**payload,'confirmed':True})
                local_stop.wait(max(0., 1/settings.hand_fps-(time.monotonic()-stamp)))

    def face_loop():
        manager = PresenceManager(settings.present_delay, settings.absent_delay)
        last_id, last_ms, last_t = 0, -1, None
        with create_face_detector(settings) as detector:
            ready['face'].set()
            while not local_stop.is_set():
                item = frames.get(last_id)
                if item is None: continue
                last_id, stamp, frame = item
                ms = max(last_ms+1, int(stamp*1000)); last_ms = ms
                boxes = detect_faces(detector, image_from_frame(frame), ms)
                change = manager.update(stamp, bool(boxes))
                with lock:
                    snapshot.update(boxes=boxes,presence=manager.state,face_stamp=stamp,
                                    face_fps=0. if last_t is None else 1/max(.001,stamp-last_t))
                last_t = stamp
                if change: emit(VisionEventType.PRESENCE_CHANGED, {'state':change,'faces':len(boxes)})
                local_stop.wait(max(0.,1/settings.face_fps-(time.monotonic()-stamp)))

    try:
        settings.check_models()
        import cv2
        for name, fn in [('camera',lambda: capture_frames(settings,frames,local_stop)), ('hand',hand_loop), ('face',face_loop)]:
            thread = threading.Thread(target=guarded,args=(fn,),name=name,daemon=True)
            thread.start(); threads.append(thread)
        start = time.monotonic()
        announced = False
        preview_open = settings.preview
        if preview_open:
            import os
            if not (os.getenv('DISPLAY') or os.getenv('WAYLAND_DISPLAY')):
                preview_open = False
                emit(EventType.ERROR, {'error':'Nessuna sessione grafica; preview disabilitata'})
        last_id = 0
        while not stop_event.is_set() and not local_stop.is_set():
            if not announced and all(e.is_set() for e in ready.values()) and frames.item is not None:
                emit(EventType.WORKER_READY, {'preview':preview_open}); announced = True
            elif not announced and time.monotonic()-start > 30:
                raise TimeoutError('Vision: modelli o webcam non pronti')
            # A stalled camera must not leave the UI claiming a valid presence indefinitely.
            if announced and frames.item and time.monotonic()-frames.item[1] > 4:
                raise TimeoutError('Webcam: nessun frame recente')
            if preview_open:
                from vision.preview import draw
                item = frames.get(last_id,.05)
                if item is not None:
                    last_id, _, frame = item
                    with lock: s = dict(snapshot)
                    now = time.monotonic()
                    hand = s['hand'] if now-s['hand_stamp'] < .5 else HandObservation()
                    boxes = s['boxes'] if now-s['face_stamp'] < 1.5 else ()
                    state = s['state'] if now-s['hand_stamp'] < .5 else 'UNKNOWN'
                    presence = s['presence'] if now-s['face_stamp'] < 1.5 else 'UNKNOWN'
                    try:
                        cv2.imshow('NEO Vision',draw(frame,hand,state,boxes,presence,s['hand_fps'],s['face_fps']))
                        key = cv2.waitKey(1) & 0xFF
                        if key in (ord('q'),27) or cv2.getWindowProperty('NEO Vision',cv2.WND_PROP_VISIBLE) < 1:
                            preview_open = False
                            cv2.destroyAllWindows()
                    except cv2.error as exc:
                        preview_open = False
                        emit(EventType.ERROR,{'error':f'Preview non disponibile: {exc}'})
            else:
                local_stop.wait(.1)
        if not failures.empty():
            raise RuntimeError(failures.get_nowait())
    except Exception as exc:
        emit(EventType.ERROR, {'error':f'Vision: {exc}'})
        raise
    finally:
        local_stop.set()
        for thread in threads: thread.join(timeout=1)
        if preview_open:
            try: cv2.destroyAllWindows()
            except Exception: pass
        emit(VisionEventType.PRESENCE_CHANGED, {'state':'UNKNOWN','faces':0})
        emit(EventType.WORKER_STOPPED)
