// ---------------------------------------------------------------------------
// motor_link_nano.ino
// ---------------------------------------------------------------------------
// Integrated Nano sketch:
//   - L298N motor driver -> WIGGLE / STOP (unchanged behavior, non-blocking)
//   - PIR motion sensor   -> visitor / presence detection
//   - HC-SR04 ultrasonic  -> FALL DETECTION (monitors distance to the
//     floor/surface below the kiosk; a sudden jump beyond a threshold
//     means the surface dropped away - an edge/cliff, or the unit itself
//     tipping - so we treat it as a fall event, e-stop the motors, and
//     alert the Pi)
//
// Serial protocol:
//   Nano -> Pi:  "VISITOR\n"   (PIR detected someone)
//                "CLEAR\n"     (PIR area now empty, optional - Pi can ignore)
//                "FALL\n"      (sudden distance jump - possible fall/edge)
//                "FALL_CLEAR\n"(distance back to normal / stable again)
//   Pi -> Nano:  "WIGGLE\n"    (start wiggle motion)
//                "STOP\n"      (stop wiggle motion)
//
// Wiring (unchanged L298N pins):
//   IN1 -> D5, IN2 -> D6   (motor A / left)
//   IN3 -> D9, IN4 -> D10  (motor B / right)
//   ENA -> D3  (PWM speed, motor A)
//   ENB -> D11 (PWM speed, motor B)
//
// New sensors:
//   HC-SR04:  TRIG -> D7, ECHO -> D8, mounted facing the floor/base
//             surface for fall/edge detection (use a voltage divider on
//             ECHO if your Nano's logic level requires it - most HC-SR04
//             modules are fine straight into 5V Nano pins)
//   PIR:      OUT  -> D4 (digital HIGH while motion is present; most
//             common HC-SR501-style modules need ~30-60s warm-up after
//             power-on before readings are stable)
// ---------------------------------------------------------------------------

// ---------------- Motor pins (unchanged) ----------------
const int IN1 = 5, IN2 = 6;   // left motor direction
const int IN3 = 9, IN4 = 10;  // right motor direction
const int ENA = 3;            // left motor speed (PWM)
const int ENB = 11;           // right motor speed (PWM)

const int MAX_SPEED = 120;
const int RAMP_STEP_MS = 15;
const int RAMP_INCREMENT = 4;
const unsigned long STEP_MS = 600;
const unsigned long PAUSE_MS = 200;

bool wiggling = false;
bool goingLeft = true;

enum Phase { RAMP_UP, HOLD, RAMP_DOWN, PAUSE };
Phase phase = PAUSE;
unsigned long phaseStart = 0;
unsigned long lastRampStep = 0;
int currentSpeed = 0;

// ---------------- Sensor pins ----------------
const int TRIG_PIN = 7;
const int ECHO_PIN = 8;
const int PIR_PIN  = 4;

// ---------------- Sensor tuning ----------------
const unsigned long SONAR_INTERVAL_MS = 100;     // how often we ping (HC-SR04 needs settle time)
const unsigned long SONAR_TIMEOUT_US  = 25000UL; // ~4m max range timeout for pulseIn

const unsigned long PRESENCE_CONFIRM_MS = 400;   // PIR must hold this long before firing VISITOR
const unsigned long CLEAR_CONFIRM_MS    = 3000;  // PIR must be absent this long before re-arming

// Fall detection tuning:
//   BASELINE_SAMPLES   - readings averaged to establish "normal" floor distance at boot
//   FALL_JUMP_CM       - how much the distance must suddenly increase past baseline
//                        to count as a fall/edge (surface dropped away below the sensor)
//   FALL_CONFIRM_MS    - jump must persist this long (debounces a single noisy reading)
//   FALL_CLEAR_MS      - distance must be back near baseline this long to clear the alert
const unsigned int BASELINE_SAMPLES     = 10;
const unsigned int FALL_JUMP_CM         = 15;
const unsigned long FALL_CONFIRM_MS     = 150;
const unsigned long FALL_CLEAR_MS       = 1000;

// ---------------- Sensor state ----------------
unsigned long lastSonarPing = 0;
unsigned int lastDistanceCm = 9999;   // 9999 = "no echo / out of range"

bool presenceCandidateActive = false;
unsigned long presenceCandidateStart = 0;

bool clearCandidateActive = false;
unsigned long clearCandidateStart = 0;

bool visitorSent = false; // true once we've told the Pi "VISITOR" and are waiting for it to clear

unsigned int baselineDistanceCm = 9999;
bool baselineEstablished = false;
unsigned int baselineSampleCount = 0;
unsigned long baselineSampleSum = 0;

bool fallCandidateActive = false;
unsigned long fallCandidateStart = 0;
bool fallSent = false;

bool fallClearCandidateActive = false;
unsigned long fallClearCandidateStart = 0;

// ---------------------------------------------------------------------------
// Motor control (unchanged logic from the original sketch)
// ---------------------------------------------------------------------------
void setDirection(bool left) {
  if (left) {
    digitalWrite(IN1, HIGH); digitalWrite(IN2, LOW);
    digitalWrite(IN3, LOW);  digitalWrite(IN4, HIGH);
  } else {
    digitalWrite(IN1, LOW);  digitalWrite(IN2, HIGH);
    digitalWrite(IN3, HIGH); digitalWrite(IN4, LOW);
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

void startLeg(bool left) {
  goingLeft = left;
  setDirection(left);
  currentSpeed = 0;
  writeSpeed(0);
  phase = RAMP_UP;
  phaseStart = millis();
  lastRampStep = millis();
}

void updateMotor() {
  if (!wiggling) return;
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
      if (now - phaseStart >= STEP_MS) {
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
          phase = PAUSE;
          phaseStart = now;
        }
      }
      break;
    case PAUSE:
      if (now - phaseStart >= PAUSE_MS) {
        startLeg(!goingLeft);
      }
      break;
  }
}

// ---------------------------------------------------------------------------
// Ultrasonic (non-blocking-ish: pulseIn blocks briefly but is bounded by
// SONAR_TIMEOUT_US, and we only ping every SONAR_INTERVAL_MS so it doesn't
// starve the motor ramp loop)
// ---------------------------------------------------------------------------
unsigned int readDistanceCm() {
  digitalWrite(TRIG_PIN, LOW);
  delayMicroseconds(2);
  digitalWrite(TRIG_PIN, HIGH);
  delayMicroseconds(10);
  digitalWrite(TRIG_PIN, LOW);

  unsigned long duration = pulseIn(ECHO_PIN, HIGH, SONAR_TIMEOUT_US);
  if (duration == 0) {
    return 9999; // no echo within timeout -> treat as "far / nothing there"
  }
  // speed of sound ~343 m/s -> 29.1 us/cm round trip -> /2 for one-way
  return (unsigned int)(duration / 58);
}

void updateSonar() {
  unsigned long now = millis();
  if (now - lastSonarPing >= SONAR_INTERVAL_MS) {
    lastSonarPing = now;
    lastDistanceCm = readDistanceCm();

    // Build the baseline "normal floor distance" from the first N good
    // readings at boot, before any fall logic runs off of it.
    if (!baselineEstablished) {
      if (lastDistanceCm != 9999) {
        baselineSampleSum += lastDistanceCm;
        baselineSampleCount++;
        if (baselineSampleCount >= BASELINE_SAMPLES) {
          baselineDistanceCm = (unsigned int)(baselineSampleSum / baselineSampleCount);
          baselineEstablished = true;
          Serial.print("[sonar] baseline floor distance = ");
          Serial.print(baselineDistanceCm);
          Serial.println(" cm");
        }
      }
    }
  }
}

// ---------------------------------------------------------------------------
// Visitor detection: PIR only. Held for PRESENCE_CONFIRM_MS before firing
// VISITOR, and PIR must be clear for CLEAR_CONFIRM_MS before re-arming, so
// brief PIR flicker doesn't cause repeat triggers.
// ---------------------------------------------------------------------------
void updateVisitorDetection() {
  bool pirActive = digitalRead(PIR_PIN) == HIGH;
  unsigned long now = millis();

  if (!visitorSent) {
    if (pirActive) {
      if (!presenceCandidateActive) {
        presenceCandidateActive = true;
        presenceCandidateStart = now;
      } else if (now - presenceCandidateStart >= PRESENCE_CONFIRM_MS) {
        Serial.println("VISITOR");
        visitorSent = true;
        presenceCandidateActive = false;
        clearCandidateActive = false;
      }
    } else {
      presenceCandidateActive = false;
    }
  } else {
    if (!pirActive) {
      if (!clearCandidateActive) {
        clearCandidateActive = true;
        clearCandidateStart = now;
      } else if (now - clearCandidateStart >= CLEAR_CONFIRM_MS) {
        Serial.println("CLEAR");
        visitorSent = false;
        clearCandidateActive = false;
      }
    } else {
      clearCandidateActive = false;
    }
  }
}

// ---------------------------------------------------------------------------
// Fall detection: ultrasonic faces the floor/base surface. Once a baseline
// distance is established at boot, a sustained jump of FALL_JUMP_CM beyond
// that baseline means the surface dropped away (edge/cliff or the unit
// tipping) - we e-stop the motors immediately as a safety measure and tell
// the Pi. Clears once the distance is back near baseline for a while.
// ---------------------------------------------------------------------------
void updateFallDetection() {
  if (!baselineEstablished) return; // still calibrating at boot

  unsigned long now = millis();
  bool distanceJumped = (lastDistanceCm == 9999) ||
                         (lastDistanceCm > baselineDistanceCm + FALL_JUMP_CM);

  if (!fallSent) {
    if (distanceJumped) {
      if (!fallCandidateActive) {
        fallCandidateActive = true;
        fallCandidateStart = now;
      } else if (now - fallCandidateStart >= FALL_CONFIRM_MS) {
        // Safety first: kill the motors immediately, don't wait on the Pi.
        wiggling = false;
        stopMotors();
        phase = PAUSE;

        Serial.println("FALL");
        fallSent = true;
        fallCandidateActive = false;
        fallClearCandidateActive = false;
      }
    } else {
      fallCandidateActive = false;
    }
  } else {
    if (!distanceJumped) {
      if (!fallClearCandidateActive) {
        fallClearCandidateActive = true;
        fallClearCandidateStart = now;
      } else if (now - fallClearCandidateStart >= FALL_CLEAR_MS) {
        Serial.println("FALL_CLEAR");
        fallSent = false;
        fallClearCandidateActive = false;
      }
    } else {
      fallClearCandidateActive = false;
    }
  }
}

// ---------------------------------------------------------------------------
// Serial command handling (Pi -> Nano)
// ---------------------------------------------------------------------------
void handleSerial() {
  if (!Serial.available()) return;
  String cmd = Serial.readStringUntil('\n');
  cmd.trim();
  if (cmd == "WIGGLE") {
    wiggling = true;
    startLeg(true);
  } else if (cmd == "STOP") {
    wiggling = false;
    stopMotors();
    phase = PAUSE;
  }
}

// ---------------------------------------------------------------------------
void setup() {
  Serial.begin(9600);

  pinMode(IN1, OUTPUT); pinMode(IN2, OUTPUT);
  pinMode(IN3, OUTPUT); pinMode(IN4, OUTPUT);
  pinMode(ENA, OUTPUT); pinMode(ENB, OUTPUT);
  stopMotors();

  pinMode(TRIG_PIN, OUTPUT);
  pinMode(ECHO_PIN, INPUT);
  pinMode(PIR_PIN, INPUT);

  digitalWrite(TRIG_PIN, LOW);
}

void loop() {
  handleSerial();
  updateMotor();
  updateSonar();
  updateVisitorDetection();
  updateFallDetection();
}
