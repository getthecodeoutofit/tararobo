
// motor_ultrasonic.ino
//
// Reads FORWARD / BACKWARD / STOP / WIGGLE_START / WIGGLE_STOP over USB
// serial from the Pi. WIGGLE_START/STOP drive a low-speed continuous
// direction-toggling motion, meant to run in parallel with the greeting
// (start it when the greeting begins, stop it when the greeting ends).
// Continuously monitors an HC-SR04 ultrasonic sensor. If it detects a
// sudden increase in distance (drop-off / edge / sudden fall risk), it
// immediately halts the motors regardless of what the Pi asked for, and
// reports "FALL" back over serial so the Pi can react too.
//
// L298N wiring (unchanged):
//   IN1 -> D4, IN2 -> D6   (motor A / left)
//   IN3 -> D9, IN4 -> D10  (motor B / right)
//   ENA -> D5  (PWM speed, motor A)
//   ENB -> D11 (PWM speed, motor B)
//
// HC-SR04 wiring:
//   TRIG -> D7
//   ECHO -> D8   (use a voltage divider if your board is 5V logic and
//                 the sensor's ECHO is being read by a 3.3V pin)

const int IN1 = 4, IN2 = 6;   // left motor direction
const int IN3 = 9, IN4 = 10;  // right motor direction
const int ENA = 5;            // left motor speed (PWM)
const int ENB = 11;           // right motor speed (PWM)

const int TRIG_PIN = 7;
const int ECHO_PIN = 8;

const int MAX_SPEED =150;         // top speed, 0-255 (lower = softer)
const int RAMP_STEP_MS = 15;       // how often we bump the speed during ramp
const int RAMP_INCREMENT = 4;      // how much speed changes per bump
const unsigned long DRIVE_MS = 5000; // total drive time per move (includes ramp)

// --- Ultrasonic / fall-detection tuning ---
const unsigned long US_POLL_MS = 60;     // how often we ping the sensor
const float FLOOR_DISTANCE_CM = 15.0;    // expected distance to floor/obstacle when safe
const float DROP_THRESHOLD_CM = 8.0;     // sudden increase over baseline => edge/drop
const int   US_TIMEOUT_US = 30000;       // ~5m max range timeout for pulseIn

// --- Wiggle test tuning (continuous, runs alongside the greeting) ---
const int WIGGLE_SPEED =128;   // low speed, just enough to see movement
const unsigned long WIGGLE_TOGGLE_MS = 3000; // how often direction flips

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

// --- Continuous wiggle state (separate from the FORWARD/BACKWARD ramp
// state machine entirely - runs low-speed toggling while active) ---
bool wiggling = false;
bool wiggleDirIsForward = true;
unsigned long lastWiggleToggle = 0;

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
  wiggling = false;
  phase = DONE;
  requestedDir = DIR_NONE;
  faulted = true;
  Serial.print("FALL ");
  Serial.println(reason);
}

// Continuous wiggle: toggles direction at low speed every WIGGLE_TOGGLE_MS
// until wiggleStop() is called. Runs entirely inside loop()'s normal
// non-blocking cycle (see the handling at the bottom of loop()) so it can
// run alongside the Pi's greeting audio/TTS without blocking serial reads
// or the ultrasonic poll.
void wiggleStart() {
  if (faulted) {
    Serial.println("WIGGLE_REFUSED_FAULT");
    return;
  }
  if (driving) {
    // Don't wiggle on top of a real FORWARD/BACKWARD move in progress.
    Serial.println("WIGGLE_REFUSED_BUSY");
    return;
  }
  wiggling = true;
  wiggleDirIsForward = true;
  setDirectionPins(DIR_FORWARD);
  writeSpeed(WIGGLE_SPEED);
  lastWiggleToggle = millis();
  Serial.println("WIGGLE_STARTED");
}

void wiggleStop() {
  if (!wiggling) return;
  wiggling = false;
  stopMotors();
  Serial.println("WIGGLE_STOPPED");
}

void serviceWiggle() {
  if (!wiggling) return;
  unsigned long now = millis();
  if (now - lastWiggleToggle < WIGGLE_TOGGLE_MS) return;
  lastWiggleToggle = now;

  wiggleDirIsForward = !wiggleDirIsForward;
  setDirectionPins(wiggleDirIsForward ? DIR_FORWARD : DIR_BACKWARD);
  writeSpeed(WIGGLE_SPEED);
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

  if (d < 0) {
    // No echo at all. If we're driving and already have a baseline,
    // this almost always means the floor just dropped away (edge) -
    // treat it as a fall, don't silently ignore it.
    if (driving && baselineDistance > 0) {
      haltForFault("EDGE_DETECTED_NO_ECHO");
    }
    return;
  }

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
    } else if (cmd == "WIGGLE_START") {
      wiggleStart();
    } else if (cmd == "WIGGLE_STOP") {
      wiggleStop();
    } else if (cmd == "CLEAR_FAULT") {
      // Pi confirms it has handled the fall/edge event; safe to move again.
      faulted = false;
    }
  }

  pollUltrasonic();   // always monitored, even when idle, so baseline is fresh
  serviceWiggle();    // non-blocking, only acts while wiggling == true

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
