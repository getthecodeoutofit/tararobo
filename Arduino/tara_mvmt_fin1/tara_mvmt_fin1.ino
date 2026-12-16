// ============================================================
// TARA - Motor + Ultrasonic FALL/EDGE Detection
// Sensor mounted FACING DOWN at the front edge, just above table surface.
//
// Serial protocol (9600 baud) - matches motor_link.py on the Pi:
//   Commands IN:
//     FORWARD      -> motors drive forward continuously
//     BACKWARD     -> motors drive backward continuously
//     STOP         -> motors stop
//     CLEAR_FAULT  -> clears an edge fault so FORWARD/BACKWARD work again
//     PING         -> print current downward distance reading
//
//   Lines OUT (parsed by motor_link.py's reader thread):
//     "FALL EDGE_DETECTED <distance>"  -> edge/fall event, motors auto-stopped
//     "FAULT_CLEARED"                  -> confirms CLEAR_FAULT was applied
//     ">> ..." lines                   -> human-readable status, informational only
// ============================================================

#define TRIG_PIN 7
#define ECHO_PIN 8

#define ENA 5
#define IN1 4
#define IN2 6

#define ENB 11
#define IN3 9
#define IN4 10

// --- EDGE DETECTION TUNING ---
// Measure this yourself: with the robot sitting normally on the table,
// send PING and note the distance from sensor to table surface.
// Set EDGE_THRESHOLD_CM a few cm ABOVE that normal reading.
#define NORMAL_SURFACE_CM 4.0
#define EDGE_THRESHOLD_CM 10.0   // fault at 10cm or greater (or no echo at all)
#define MOTOR_SPEED 140

bool faulted = false;
bool moving = false;

unsigned long lastUltraCheck = 0;
const unsigned long ULTRA_INTERVAL = 60;

void setup() {
  Serial.begin(9600);

  pinMode(TRIG_PIN, OUTPUT);
  pinMode(ECHO_PIN, INPUT);
  digitalWrite(TRIG_PIN, LOW);

  pinMode(ENA, OUTPUT);
  pinMode(IN1, OUTPUT);
  pinMode(IN2, OUTPUT);
  pinMode(ENB, OUTPUT);
  pinMode(IN3, OUTPUT);
  pinMode(IN4, OUTPUT);

  stopMotors();
  delay(1000);

  float bootDist = readDistanceCM();
  Serial.print("BOOT_DIST (should read table-surface distance): ");
  Serial.println(bootDist);
  Serial.println("READY - type FORWARD, BACKWARD, STOP, CLEAR_FAULT, or PING");
}

void loop() {
  if (Serial.available()) {
    String cmd = Serial.readStringUntil('\n');
    cmd.trim();
    handleCommand(cmd);
  }

  if (moving && !faulted && millis() - lastUltraCheck >= ULTRA_INTERVAL) {
    lastUltraCheck = millis();
    float distance = readDistanceCM();

    // EDGE LOGIC: fault if reading is invalid (no echo = nothing below,
    // meaning it's off the edge) OR distance is at/beyond the threshold.
    if (distance < 0 || distance >= EDGE_THRESHOLD_CM) {
      triggerFault(distance);
    }
  }
}

// ------------------------------------------------------------
void handleCommand(String cmd) {
  if (cmd == "FORWARD") {
    if (!faulted) {
      moveForward();
      Serial.println(">> Motors moving forward.");
    } else {
      Serial.println(">> Blocked: edge fault active. Send CLEAR_FAULT first.");
    }
  }
  else if (cmd == "BACKWARD") {
    if (!faulted) {
      moveBackward();
      Serial.println(">> Motors moving backward.");
    } else {
      Serial.println(">> Blocked: edge fault active. Send CLEAR_FAULT first.");
    }
  }
  else if (cmd == "STOP") {
    stopMotors();
    Serial.println(">> Motors stopped.");
  }
  else if (cmd == "CLEAR_FAULT") {
    faulted = false;
    Serial.println("FAULT_CLEARED");
  }
  else if (cmd == "PING") {
    float d = readDistanceCM();
    Serial.print(">> Distance to surface: ");
    Serial.print(d);
    Serial.println(" cm");
  }
  else if (cmd.length() > 0) {
    Serial.println(">> Unknown command. Use FORWARD, BACKWARD, STOP, CLEAR_FAULT, or PING.");
  }
}

// ------------------------------------------------------------
void moveForward() {
  moving = true;
  digitalWrite(IN1, HIGH);
  digitalWrite(IN2, LOW);
  digitalWrite(IN3, HIGH);
  digitalWrite(IN4, LOW);
  analogWrite(ENA, MOTOR_SPEED);
  analogWrite(ENB, MOTOR_SPEED);
}

void moveBackward() {
  moving = true;
  digitalWrite(IN1, LOW);
  digitalWrite(IN2, HIGH);
  digitalWrite(IN3, LOW);
  digitalWrite(IN4, HIGH);
  analogWrite(ENA, MOTOR_SPEED);
  analogWrite(ENB, MOTOR_SPEED);
}

void stopMotors() {
  moving = false;
  digitalWrite(IN1, LOW);
  digitalWrite(IN2, LOW);
  digitalWrite(IN3, LOW);
  digitalWrite(IN4, LOW);
  analogWrite(ENA, 0);
  analogWrite(ENB, 0);
}

// ------------------------------------------------------------
void triggerFault(float distance) {
  stopMotors();
  faulted = true;
  Serial.print("FALL EDGE_DETECTED ");
  Serial.println(distance);
}

// ------------------------------------------------------------
float readDistanceCM() {
  digitalWrite(TRIG_PIN, LOW);
  delayMicroseconds(2);
  digitalWrite(TRIG_PIN, HIGH);
  delayMicroseconds(10);
  digitalWrite(TRIG_PIN, LOW);

  long duration = pulseIn(ECHO_PIN, HIGH, 25000);
  if (duration == 0) return -1;  // no echo = nothing below = edge!

  return duration * 0.0343 / 2;
}
