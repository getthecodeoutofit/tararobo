// motor_forward_test.ino
//
// Minimal test: just runs both motors forward at full speed, forever.
// No serial commands, no ultrasonic, no fault logic - use this to confirm
// the L298N wiring/power is good before testing the full sketch.

const int IN1 = 4, IN2 = 6;   // left motor direction
const int IN3 = 9, IN4 = 10;  // right motor direction
const int ENA = 5;            // left motor speed (PWM)
const int ENB = 11;           // right motor speed (PWM)

void setup() {
  pinMode(IN1, OUTPUT); pinMode(IN2, OUTPUT);
  pinMode(IN3, OUTPUT); pinMode(IN4, OUTPUT);
  pinMode(ENA, OUTPUT); pinMode(ENB, OUTPUT);

  // Forward direction
  digitalWrite(IN1, HIGH); digitalWrite(IN2, LOW);
  digitalWrite(IN3, HIGH); digitalWrite(IN4, LOW);

  // Full speed
  analogWrite(ENA, 155);
  analogWrite(ENB, 155);
}

void loop() {
  // nothing - motors just keep running
}
