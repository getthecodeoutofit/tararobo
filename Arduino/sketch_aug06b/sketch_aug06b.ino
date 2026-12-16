// Nano: reads ultrasonic distance, sends "TRIGGER" over serial when someone is close

const int trigPin = 9;
const int echoPin = 10;
const int triggerDistanceCm = 80;   // tune to your setup
const int cooldownMs = 5000;        // avoid spamming triggers

long lastTriggerTime = 0;

void setup() {
  Serial.begin(9600);
  pinMode(trigPin, OUTPUT);
  pinMode(echoPin, INPUT);
}

void loop() {
  digitalWrite(trigPin, LOW);
  delayMicroseconds(2);
  digitalWrite(trigPin, HIGH);
  delayMicroseconds(10);
  digitalWrite(trigPin, LOW);

  long duration = pulseIn(echoPin, HIGH, 30000); // 30ms timeout ~500cm max
  float distanceCm = (duration * 0.0343) / 2;

  if (duration > 0 && distanceCm <= triggerDistanceCm) {
    long now = millis();
    if (now - lastTriggerTime > cooldownMs) {
      Serial.println("TRIGGER");
      lastTriggerTime = now;
    }
  }

  delay(200);
}
