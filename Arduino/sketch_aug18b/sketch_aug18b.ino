const int IN1 = 4;   // motor direction pin 1
const int IN2 = 6;   // motor direction pin 2
const int ENA = 5;   // motor speed (PWM)

const int SPEED = 200; // 0-255

void setup() {
  pinMode(IN1, OUTPUT);
  pinMode(IN2, OUTPUT);
  pinMode(ENA, OUTPUT);
}

void loop() {
  // Forward
  digitalWrite(IN1, HIGH);
  digitalWrite(IN2, LOW);
  analogWrite(ENA, SPEED);
  delay(3000);

  // Stop briefly before reversing (recommended for motor/driver health)
  analogWrite(ENA, 0);
  delay(200);

  // Backward
  digitalWrite(IN1, LOW);
  digitalWrite(IN2, HIGH);
  analogWrite(ENA, SPEED);
  delay(3000);

  // Stop briefly
  analogWrite(ENA, 0);
  delay(200);
}
