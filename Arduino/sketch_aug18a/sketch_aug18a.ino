const int IN1 = 4, IN2 = 6;   // left motor direction
const int IN3 = 9, IN4 = 10;  // right motor direction
const int ENA = 5;            // left motor speed (PWM)
const int ENB = 11;           // right motor speed (PWM)

void setup() {
  pinMode(IN1, OUTPUT);
  pinMode(IN2, OUTPUT);
  pinMode(ENA, OUTPUT);
  analogWrite(ENA, 200); // full speed, no PWM cutoff issues
}

void loop() {
  digitalWrite(IN1, HIGH);
  digitalWrite(IN2, LOW);
  delay(3000);

  digitalWrite(IN1, LOW);
  digitalWrite(IN2, HIGH);
  delay(3000);
}
