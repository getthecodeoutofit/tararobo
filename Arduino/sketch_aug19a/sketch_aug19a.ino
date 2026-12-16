// test_ultrasonic.ino
// Standalone test: reads the HC-SR04 continuously and prints distance
// to Serial Monitor. Use this to verify the sensor itself is working
// before trusting it in the full motor_ultrasonic.ino sketch.
//
// Wiring:
//   TRIG -> D7
//   ECHO -> D8   (use a voltage divider if your board's ECHO pin logic
//                 level doesn't match the sensor's 5V output)

const int TRIG_PIN = 7;
const int ECHO_PIN = 8;
const int US_TIMEOUT_US = 30000; // ~5m max range timeout for pulseIn

float readUltrasonicCm() {
  digitalWrite(TRIG_PIN, LOW);
  delayMicroseconds(2);
  digitalWrite(TRIG_PIN, HIGH);
  delayMicroseconds(10);
  digitalWrite(TRIG_PIN, LOW);

  unsigned long duration = pulseIn(ECHO_PIN, HIGH, US_TIMEOUT_US);
  if (duration == 0) return -1; // no echo / timeout
  return (duration * 0.0343) / 2.0;
}

void setup() {
  Serial.begin(9600);
  pinMode(TRIG_PIN, OUTPUT);
  pinMode(ECHO_PIN, INPUT);
  Serial.println("Ultrasonic test starting...");
}


void loop() {
  digitalWrite(TRIG_PIN, LOW);
  delayMicroseconds(2);
  digitalWrite(TRIG_PIN, HIGH);
  delayMicroseconds(10);
  digitalWrite(TRIG_PIN, LOW);

  unsigned long duration = pulseIn(ECHO_PIN, HIGH, US_TIMEOUT_US);

  Serial.print("raw duration: ");
  Serial.println(duration);   // if this is always 0, ECHO isn't pulsing at all

  if (duration == 0) {
    Serial.println("No echo (timeout)");
  } else {
    float d = (duration * 0.0343) / 2.0;
    Serial.print("Distance: ");
    Serial.print(d);
    Serial.println(" cm");
  }

  delay(200);
}
