// pin3_test.ino
//
// Isolated test: does nothing but drive pin 3 (ENA) with PWM.
// Upload this ALONE (comment out / don't upload motor_ultrasonic.ino).
// Measure pin 3 with a multimeter (DC volts) or scope while this runs.
//
// Expected: voltage should slowly ramp 0V -> ~3.2V (128/255 of 5V) -> 0V
// and repeat, changing every ~1s so you have time to read the meter.
//
// If pin 3 STILL reads flat 0V with this bare-minimum sketch running,
// the pin itself is dead (common after a short/overcurrent from a motor
// driver) - move ENA to a different PWM-capable pin (e.g. D3 -> D13 is
// NOT PWM-capable, use D5/D6/D9/D10/D11 instead, picking one not already
// used by IN1-IN4/ENB in your wiring).
//
// If pin 3 DOES show changing voltage with this sketch but NOT with the
// full motor_ultrasonic.ino, the problem is in code/logic, not hardware -
// re-check for anything else writing to pin 3.

const int TEST_PIN = 3;

void setup() {
  pinMode(TEST_PIN, OUTPUT);
  Serial.begin(9600);
  Serial.println("Pin 3 PWM test starting...");
}

void loop() {
  Serial.println("PWM = 0");
  analogWrite(TEST_PIN, 0);
  delay(1000);

  Serial.println("PWM = 128 (~2.5V average)");
  analogWrite(TEST_PIN, 128);
  delay(1000);

  Serial.println("PWM = 255 (full on, ~5V)");
  analogWrite(TEST_PIN, 255);
  delay(1000);
}
