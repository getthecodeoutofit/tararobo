# Tara face detector

Tara loads OpenCV YuNet locally through cv2.FaceDetectorYN. The ONNX file is the
March 2023 model for OpenCV 4.x. Its MIT license is in LICENSE-YuNet.

[OpenCV Zoo model and documentation](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet)

[Official model download](https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx)

The installed file was retrieved from a [GitHub mirror](https://github.com/AnIntellectualBeing/GTA-Auto-Clipper/blob/main/models/face_detection_yunet_2023mar.onnx)
and matched against OpenCV Zoo's Git LFS SHA-256 before use.

    8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4

The detector looks across the complete frame. A visitor must match in three
frames before Tara starts a conversation. After the first sighting, a face
at least 56 pixels wide can be located at half resolution. The identity check
still uses the original pixels. A missed match triggers a native resolution
scan, even when the smaller scan found another person.

## YOLOv8n-Face

The camera worker loads the [pretrained ONNX face and landmark model](https://github.com/hpc203/yolov8-face-landmarks-opencv-dnn/blob/main/weights/yolov8n-face.onnx)
through OpenCV DNN. Git blob ID 3d4df9c8dea76ad30161ec4e2909e5b644d35fb1.
SHA-256 is checked at startup.

    d22820ff253677420e56562f8351955f741bfed7ab4960cf74aed543f52afeb5

YuNet enlarges the view for uncertain tiny faces and periodically for empty
frames. Tara schedules these retries separately from YOLO searches to leave
time for speech and the display. YOLO accepts 640×480 directly and uses
320×256 with padding for nearby visitors. Both modes keep the complete view.

The tracker aligns face crops using eye positions from both models. It only
extracts optical flow features when an appearance match fails. A short gap
can be bridged with motion, but the conversation expires five seconds after
the last matching frame was captured. The tracker stores its reference in
memory for the current visit and clears it on expiry.

MTCNN and Haar remain backups if the OpenCV neural models cannot load.
