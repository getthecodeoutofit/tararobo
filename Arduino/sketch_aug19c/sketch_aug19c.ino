const int IN1 = 4, IN2 = 6;   // left motor direction
const int IN3 = 9, IN4 = 10;  // right motor direction
const int ENA = 5;            // left motor speed (PWM)
const int ENB = 11;           // right motor speed (PWM)

void setup() {
  pinMode(IN1, OUTPUT);
  pinMode(IN2, OUTPUT);
  pinMode(IN3, OUTPUT);
  pinMode(IN4, OUTPUT);
  pinMode(ENA, OUTPUT);
  pinMode(ENB, OUTPUT);
}

void loop() {
  // Left motor forward
  digitalWrite(IN1, HIGH);
  digitalWrite(IN2, LOW);

  // Right motor forward
  digitalWrite(IN3, HIGH);
  digitalWrite(IN4, LOW);

  // Set speed (0-255)
  analogWrite(ENA, 150);
  analogWrite(ENB, 150);
}
