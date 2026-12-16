/*
  Simple Ultrasonic Distance Measurement - HC-SR04
  --------------------------------------------------
  TRIG -> D3
  ECHO -> D4
*/

const int TRIG_PIN = 2;
const int ECHO_PIN = 4;

void setup() {
  Serial.begin(9600);
  pinMode(TRIG_PIN, OUTPUT);
  pinMode(ECHO_PIN, INPUT);
}

void loop() {
  // Send a 10us pulse to trigger
  digitalWrite(TRIG_PIN, LOW);
  delayMicroseconds(2);
  digitalWrite(TRIG_PIN, HIGH);
  delayMicroseconds(10);
  digitalWrite(TRIG_PIN, LOW);

  // Read echo pulse duration
  long duration = pulseIn(ECHO_PIN, HIGH, 30000); // 30ms timeout

  if (duration == 0) {
    Serial.println("No echo received (out of range)");
  } else {
    float distanceCM = duration * 0.0343 / 2.0;
    Serial.print("Distance: ");
    Serial.print(distanceCM);
    Serial.println(" cm");
  }

  delay(300);
}
