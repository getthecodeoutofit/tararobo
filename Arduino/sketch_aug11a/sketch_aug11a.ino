// ---------------------------------------------------------------------------
// pir_test.ino
// ---------------------------------------------------------------------------
// Standalone PIR sensor test - not tied to the kiosk project.
// Wiring:
//   PIR OUT -> D4
//   PIR VCC -> 5V
//   PIR GND -> GND
//
// Most common PIR modules (HC-SR501 style) need ~30-60 seconds after
// power-up to calibrate before readings are stable - ignore the first
// batch of prints while it settles.
//
// On most modules, two potentiometers on the board adjust:
//   - Sensitivity (detection distance, ~3m to ~7m)
//   - Time delay (how long OUT stays HIGH after motion is seen)
// and a jumper selects single-trigger vs repeat-trigger mode.
// ---------------------------------------------------------------------------

const int PIR_PIN = 4;
const unsigned long WARMUP_MS = 30000; // 30s settle time before trusting readings

bool lastState = LOW;
unsigned long bootTime;

void setup() {
  Serial.begin(9600);
  pinMode(PIR_PIN, INPUT);

  bootTime = millis();
  Serial.println("[pir_test] Warming up PIR sensor...");
}

void loop() {
  bool warmedUp = (millis() - bootTime) >= WARMUP_MS;
  bool state = digitalRead(PIR_PIN) == HIGH;

  if (!warmedUp) {
    // Still print raw state during warm-up so you can see it settle,
    // just labeled clearly so you don't mistake it for a real trigger.
    if (state != lastState) {
      Serial.print("[warming up] PIR raw state: ");
      Serial.println(state ? "HIGH" : "LOW");
      lastState = state;
    }
    return;
  }

  if (state != lastState) {
    if (state) {
      Serial.println("Motion DETECTED");
    } else {
      Serial.println("Motion ended");
    }
    lastState = state;
  }
}
