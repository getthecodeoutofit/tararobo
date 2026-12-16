// motor_ultrasonic.ino
//
// Reads FORWARD / BACKWARD / STOP / WIGGLE over USB serial from the Pi.
// Continuously monitors an HC-SR04 ultrasonic sensor. If it detects a
// sudden increase in distance (drop-off / edge / sudden fall risk), it
// immediately halts the motors regardless of what the Pi asked for, and
// reports "FALL" back over serial so the Pi can react too.
//
// L298N wiring (unchanged):
//   IN1 -> D5, IN2 -> D6   (motor A / left)
//   IN3 -> D9, IN4 -> D10  (motor B / right)
//   ENA -> D3  (PWM speed, motor A)
//   ENB -> D11 (PWM speed, motor B)
//
// HC-SR04 wiring:
//   TRIG -> D7
//   ECHO -> D8   (use a voltage divider if your board is 5V logic and
//                 the sensor's ECHO is being read by a 3.3V pin)

const int IN1 = 5, IN2 = 6;   // left motor direction
const int IN3 = 9, IN4 = 10;  // right motor direction
const int ENA = 3;            // left motor speed (PWM)
const int ENB = 11;           // right motor speed (PWM)

const int TRIG_PIN = 7;
const int ECHO_PIN = 8;

const int MAX_SPEED = 120;         // top speed, 0-255 (lower = softer)
const int RAMP_STEP_MS = 15;       // how often we bump the speed during ramp
const int RAMP_INCREMENT = 4;      // how much speed changes per bump
const unsigned long DRIVE_MS = 5000; // total drive time per move (includes ramp)

// --- Ultrasonic / fall-detection tuning ---
const unsigned long US_POLL_MS = 60;     // how often we ping the sensor
const float FLOOR_DISTANCE_CM = 15.0;    // expected distance to floor/obstacle when safe
const float DROP_THRESHOLD_CM = 8.0;     // sudden increase over baseline => edge/drop
const int   US_TIMEOUT_US = 30000;       // ~5m max range timeout for pulseIn

// --- Wiggle test tuning ---
const int WIGGLE_SPEED = 90;       // low speed, just enough to see movement
const int WIGGLE_PULSE_MS = 220;   // how long each direction pulse lasts
const int WIGGLE_PAUSE_MS = 120;   // brief stop between pulses
const int WIGGLE_CYCLES = 2;       // forward+backward pulses, repeated this many times

enum Direction { DIR_NONE, DIR_FORWARD, DIR_BACKWARD };
Direction requestedDir = DIR_NONE;
bool driving = false;
bool faulted = false;   // true after a fall/edge event, until Pi sends STOP+ack

enum Phase { RAMP_UP, HOLD, RAMP_DOWN, DONE };
Phase phase = DONE;
unsigned long phaseStart = 0;
unsigned long lastRampStep = 0;
int currentSpeed = 0;

unsigned long lastUsPoll = 0;
float baselineDistance = -1;  // learned once driving starts

void setDirectionPins(Direction d) {
  if (d == DIR_FORWARD) {
    digitalWrite(IN1, HIGH); digitalWrite(IN2, LOW);
    digitalWrite(IN3, HIGH); digitalWrite(IN4, LOW);
  } else if (d == DIR_BACKWARD) {
    digitalWrite(IN1, LOW);  digitalWrite(IN2, HIGH);
    digitalWrite(IN3, LOW);  digitalWrite(IN4, HIGH);
  }
}

void writeSpeed(int s) {
  currentSpeed = constrain(s, 0, MAX_SPEED);
  analogWrite(ENA, currentSpeed);
  analogWrite(ENB, currentSpeed);
}

void stopMotors() {
  digitalWrite(IN1, LOW); digitalWrite(IN2, LOW);
  digitalWrite(IN3, LOW); digitalWrite(IN4, LOW);
  analogWrite(ENA, 0);
  analogWrite(ENB, 0);
  currentSpeed = 0;
}

void startMove(Direction d) {
  if (faulted) return;           // refuse to move again until Pi clears fault
  requestedDir = d;
  setDirectionPins(d);
  currentSpeed = 0;
  writeSpeed(0);
  phase = RAMP_UP;
  phaseStart = millis();
  lastRampStep = millis();
  driving = true;
  baselineDistance = -1;         // relearn baseline for this move
}

void haltForFault(const char *reason) {
  stopMotors();
  driving = false;
  phase = DONE;
  requestedDir = DIR_NONE;
  faulted = true;
  Serial.print("FALL ");
  Serial.println(reason);
}

// Quick low-speed forward/backward pulse sequence, purely for testing
// that the motors and wiring are alive. Deliberately simple/blocking
// (~1.4s total with the constants above) since it's only ever triggered
// by a manual button press, never during a real FORWARD/BACKWARD move.
void doWiggle() {
  if (faulted) {
    Serial.println("WIGGLE_REFUSED_FAULT");
    return;
  }
  if (driving) {
    // Don't wiggle on top of a real move in progress.
    Serial.println("WIGGLE_REFUSED_BUSY");
    return;
  }

  for (int i = 0; i < WIGGLE_CYCLES; i++) {
    setDirectionPins(DIR_FORWARD);
    writeSpeed(WIGGLE_SPEED);
    delay(WIGGLE_PULSE_MS);
    stopMotors();
    delay(WIGGLE_PAUSE_MS);

    setDirectionPins(DIR_BACKWARD);
    writeSpeed(WIGGLE_SPEED);
    delay(WIGGLE_PULSE_MS);
    stopMotors();
    delay(WIGGLE_PAUSE_MS);
  }

  stopMotors();
  Serial.println("WIGGLE_DONE");
}

// Returns distance in cm, or -1 on timeout/no echo.
float readUltrasonicCm() {
  digitalWrite(TRIG_PIN, LOW);
  delayMicroseconds(2);
  digitalWrite(TRIG_PIN, HIGH);
  delayMicroseconds(10);
  digitalWrite(TRIG_PIN, LOW);

  unsigned long duration = pulseIn(ECHO_PIN, HIGH, US_TIMEOUT_US);
  if (duration == 0) return -1;
  return (duration * 0.0343) / 2.0;
}

void pollUltrasonic() {
  unsigned long now = millis();
  if (now - lastUsPoll < US_POLL_MS) return;
  lastUsPoll = now;

  float d = readUltrasonicCm();
  if (d < 0) return; // no reading this cycle, don't false-trigger

  if (!driving) {
    // Not moving: just keep an idle baseline so the first move has context.
    baselineDistance = d;
    return;
  }

  if (baselineDistance < 0) {
    baselineDistance = d;
    return;
  }

  // Sudden increase in distance = floor/ledge dropped away = fall risk.
  if (d - baselineDistance >= DROP_THRESHOLD_CM || d > (FLOOR_DISTANCE_CM + DROP_THRESHOLD_CM)) {
    haltForFault("EDGE_DETECTED");
    return;
  }

  // Smooth the baseline a little so normal floor noise doesn't accumulate.
  baselineDistance = (baselineDistance * 0.8) + (d * 0.2);
}

void setup() {
  Serial.begin(9600);
  pinMode(IN1, OUTPUT); pinMode(IN2, OUTPUT);
  pinMode(IN3, OUTPUT); pinMode(IN4, OUTPUT);
  pinMode(ENA, OUTPUT); pinMode(ENB, OUTPUT);
  pinMode(TRIG_PIN, OUTPUT);
  pinMode(ECHO_PIN, INPUT);
  stopMotors();
}

void loop() {
  if (Serial.available()) {
    String cmd = Serial.readStringUntil('\n');
    cmd.trim();
    if (cmd == "FORWARD") {
      startMove(DIR_FORWARD);
    } else if (cmd == "BACKWARD") {
      startMove(DIR_BACKWARD);
    } else if (cmd == "STOP") {
      driving = false;
      stopMotors();
      phase = DONE;
      requestedDir = DIR_NONE;
    } else if (cmd == "WIGGLE") {
      doWiggle();
    } else if (cmd == "CLEAR_FAULT") {
      // Pi confirms it has handled the fall/edge event; safe to move again.
      faulted = false;
    }
  }

  pollUltrasonic();   // always monitored, even when idle, so baseline is fresh

  if (!driving) return;

  unsigned long now = millis();
  switch (phase) {
    case RAMP_UP:
      if (now - lastRampStep >= RAMP_STEP_MS) {
        lastRampStep = now;
        writeSpeed(currentSpeed + RAMP_INCREMENT);
        if (currentSpeed >= MAX_SPEED) {
          phase = HOLD;
          phaseStart = now;
        }
      }
      break;
    case HOLD:
      if (now - phaseStart >= DRIVE_MS - (MAX_SPEED / RAMP_INCREMENT) * RAMP_STEP_MS) {
        phase = RAMP_DOWN;
        lastRampStep = now;
      }
      break;
    case RAMP_DOWN:
      if (now - lastRampStep >= RAMP_STEP_MS) {
        lastRampStep = now;
        writeSpeed(currentSpeed - RAMP_INCREMENT);
        if (currentSpeed <= 0) {
          stopMotors();
          phase = DONE;
          driving = false;
          Serial.println("MOVE_DONE");
        }
      }
      break;
    case DONE:
      break;
  }
}
