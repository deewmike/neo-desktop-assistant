from dataclasses import dataclass


@dataclass(frozen=True)
class HandObservation:
    gesture: str = 'None'
    confidence: float = 0.0
    hand: str = 'Unknown'
    landmarks: tuple = ()

    @property
    def detected(self):
        return bool(self.landmarks)


def create_hand_detector(settings):
    import mediapipe as mp
    v = mp.tasks.vision
    return v.GestureRecognizer.create_from_options(v.GestureRecognizerOptions(
        base_options=mp.tasks.BaseOptions(model_asset_path=settings.gesture_model),
        running_mode=v.RunningMode.VIDEO, num_hands=1))


def create_face_detector(settings):
    import mediapipe as mp
    v = mp.tasks.vision
    return v.FaceDetector.create_from_options(v.FaceDetectorOptions(
        base_options=mp.tasks.BaseOptions(model_asset_path=settings.face_model),
        running_mode=v.RunningMode.VIDEO, min_detection_confidence=.6))


def image_from_frame(frame):
    import cv2
    import mediapipe as mp
    return mp.Image(image_format=mp.ImageFormat.SRGB, data=cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))


def recognize(detector, image, timestamp):
    result = detector.recognize_for_video(image, timestamp)
    if not result.hand_landmarks:
        return HandObservation()
    category = result.gestures[0][0] if result.gestures and result.gestures[0] else None
    hand = result.handedness[0][0].category_name if result.handedness and result.handedness[0] else 'Unknown'
    landmarks = tuple((p.x,p.y,p.z) for p in result.hand_landmarks[0])
    return HandObservation(category.category_name if category else 'None', float(category.score) if category else 0., hand, landmarks)


def detect_faces(detector, image, timestamp):
    result = detector.detect_for_video(image, timestamp)
    return tuple((d.bounding_box.origin_x,d.bounding_box.origin_y,d.bounding_box.width,d.bounding_box.height) for d in result.detections)
