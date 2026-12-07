HAND_EDGES = [(0,1),(1,2),(2,3),(3,4),(0,5),(5,6),(6,7),(7,8),(5,9),(9,10),(10,11),(11,12),(9,13),(13,14),(14,15),(15,16),(13,17),(17,18),(18,19),(19,20),(0,17)]


def draw(frame, hand, state, boxes, presence, hand_fps, face_fps):
    import cv2
    canvas = frame.copy()
    h,w = canvas.shape[:2]
    for x,y,bw,bh in boxes:
        cv2.rectangle(canvas,(x,y),(x+bw,y+bh),(80,210,120),2)
    points = [(int(x*w),int(y*h)) for x,y,_ in hand.landmarks]
    for a,b in HAND_EDGES:
        if max(a,b)<len(points): cv2.line(canvas,points[a],points[b],(230,180,60),2)
    for p in points: cv2.circle(canvas,p,3,(80,220,240),-1)
    canvas = cv2.flip(canvas,1)
    lines = [f'NEO VISION | {presence}', f'{hand.gesture} {hand.confidence:.0%} | {state}', f'Hand {hand_fps:.1f} fps | Face {face_fps:.1f} fps | q: hide']
    for i,line in enumerate(lines):
        y = 24 + 24*i
        cv2.putText(canvas,line,(10,y),cv2.FONT_HERSHEY_SIMPLEX,.53,(0,0,0),3,cv2.LINE_AA)
        cv2.putText(canvas,line,(10,y),cv2.FONT_HERSHEY_SIMPLEX,.53,(255,255,255),1,cv2.LINE_AA)
    return canvas
