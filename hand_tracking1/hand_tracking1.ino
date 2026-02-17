
#define BLYNK_TEMPLATE_ID "TMPL6EV-ps_zO"  
#define BLYNK_TEMPLATE_NAME "NHA THONG MINH"
#define BLYNK_AUTH_TOKEN "iwFvIpEyUWw5qW9ct3NrHjKRcBrqy-Hh"  

#include <WiFi.h>
#include <WebServer.h>
#include <BlynkSimpleEsp32.h>  

const char* ssid = "VinhHung";
const char* password = "vinhhung";

const char* API_KEY = "123456";

#define VP_CHANNEL1 V1  
#define VP_CHANNEL2 V2  
#define VP_CHANNEL3 V3  
#define VP_CHANNEL4 V4  
#define VP_CHANNEL5 V5  


const int CHANNEL_PINS[5] = {25, 27, 14, 13, 18};  
const int PWM_CHANNELS[5] = {0, 1, 2, 3, 4};      
const int PWM_FREQ = 5000;                        
const int PWM_RESOLUTION = 8;                       

int channelSpeeds[5] = {0, 0, 0, 0, 0};

// ===================== WEB SERVER =====================
WebServer server(80);

// ===================== LED BUILT-IN =====================
#define LED_BUILTIN 2

// ===================== HÀM BLYNK NHẬN DỮ LIỆU TỪ SLIDER =====================
BLYNK_WRITE(VP_CHANNEL1) {
  int value = param.asInt();  
  int idx = 0;
  channelSpeeds[idx] = value;
  int pwmValue = map(value, 0, 100, 0, 255);
  ledcWrite(PWM_CHANNELS[idx], pwmValue);
  Serial.printf("[BLYNK] CH1 -> %d%% (PWM=%d)\n", value, pwmValue);
}

BLYNK_WRITE(VP_CHANNEL2) {
  int value = param.asInt();
  int idx = 1;
  channelSpeeds[idx] = value;
  int pwmValue = map(value, 0, 100, 0, 255);
  ledcWrite(PWM_CHANNELS[idx], pwmValue);
  Serial.printf("[BLYNK] CH2 -> %d%% (PWM=%d)\n", value, pwmValue);
}

BLYNK_WRITE(VP_CHANNEL3) {
  int value = param.asInt();
  int idx = 2;
  channelSpeeds[idx] = value;
  int pwmValue = map(value, 0, 100, 0, 255);
  ledcWrite(PWM_CHANNELS[idx], pwmValue);
  Serial.printf("[BLYNK] CH3 -> %d%% (PWM=%d)\n", value, pwmValue);
}

BLYNK_WRITE(VP_CHANNEL4) {
  int value = param.asInt();
  int idx = 3;
  channelSpeeds[idx] = value;
  int pwmValue = map(value, 0, 100, 0, 255);
  ledcWrite(PWM_CHANNELS[idx], pwmValue);
  Serial.printf("[BLYNK] CH4 -> %d%% (PWM=%d)\n", value, pwmValue);
}

BLYNK_WRITE(VP_CHANNEL5) {
  int value = param.asInt();
  int idx = 4;
  channelSpeeds[idx] = value;
  int pwmValue = map(value, 0, 100, 0, 255);
  ledcWrite(PWM_CHANNELS[idx], pwmValue);
  Serial.printf("[BLYNK] CH5 -> %d%% (PWM=%d)\n", value, pwmValue);
}

// ===================== HÀM KHỞI TẠO =====================
void setup() {
  Serial.begin(115200);
  delay(100);
  
  Serial.println("\n\n========================================");
  Serial.println("   ESP32 5-Channel PWM Control v3.0");
  Serial.println("   with Blynk Integration");
  Serial.println("========================================");
  
  pinMode(LED_BUILTIN, OUTPUT);
  digitalWrite(LED_BUILTIN, LOW);

  Serial.println("[*] Khởi tạo 5 PWM channels...");
  for (int i = 0; i < 5; i++) {
    pinMode(CHANNEL_PINS[i], OUTPUT);

    ledcSetup(PWM_CHANNELS[i], PWM_FREQ, PWM_RESOLUTION);
    ledcAttachPin(CHANNEL_PINS[i], PWM_CHANNELS[i]);
    ledcWrite(PWM_CHANNELS[i], 0);  // Start at 0
    
    channelSpeeds[i] = 0;
    
    Serial.printf("    - Chân %d: GPIO %d -> PWM Ch %d (0%%)\n", 
                  i+1, CHANNEL_PINS[i], PWM_CHANNELS[i]);
  }
  Serial.println("[OK] Đã khởi tạo 5 PWM channels độc lập");

  Serial.println("\n[*] Đang kết nối WiFi...");
  Serial.printf("    SSID: %s\n", ssid);
  WiFi.mode(WIFI_STA);
  WiFi.begin(ssid, password);
  
  int attempts = 0;
  while (WiFi.status() != WL_CONNECTED && attempts < 40) {
    delay(500);
    Serial.print(".");
    digitalWrite(LED_BUILTIN, !digitalRead(LED_BUILTIN));
    attempts++;
  }
  Serial.println();
  
  if (WiFi.status() == WL_CONNECTED) {
    digitalWrite(LED_BUILTIN, HIGH);
    Serial.println("[OK] Đã kết nối WiFi!");
    Serial.printf("    IP: %s\n", WiFi.localIP().toString().c_str());
    Serial.printf("    MAC: %s\n", WiFi.macAddress().c_str());
    Serial.printf("    Signal: %d dBm\n", WiFi.RSSI());
  } else {
    digitalWrite(LED_BUILTIN, LOW);
    Serial.println("\n[ERROR] Không thể kết nối WiFi!");
    Serial.println("Khởi động lại sau 5s...");
    delay(5000);
    ESP.restart();
  }

  Serial.println("\n[*] Đang kết nối Blynk...");
  Blynk.config(BLYNK_AUTH_TOKEN);
  Blynk.connect();
  
  if (Blynk.connected()) {
    Serial.println("[OK] Đã kết nối Blynk!");

    for (int i = 0; i < 5; i++) {
      Blynk.virtualWrite(V1 + i, channelSpeeds[i]);
    }
  } else {
    Serial.println("[WARNING] Không thể kết nối Blynk (tiếp tục chạy Web)");
  }

  Serial.println("\n[*] Cấu hình Web Server...");
  server.on("/", handleRoot);
  server.on("/channel", handleChannel);
  server.on("/allstop", handleAllStop);
  server.on("/status", handleStatus);
  server.onNotFound(handleNotFound);
  
  server.begin();
  Serial.println("[OK] Web Server started!");
  Serial.printf("    URL: http://%s/\n", WiFi.localIP().toString().c_str());
  
  Serial.println("\n========================================");
  Serial.println("   🚀 HỆ THỐNG SẴN SÀNG!");
  Serial.println("========================================\n");

  Serial.println("[*] Test PWM (fade in/out)...");
  for (int ch = 0; ch < 5; ch++) {
    Serial.printf("    Test Chân %d (PWM Ch %d)... ", ch+1, PWM_CHANNELS[ch]);

    for (int duty = 0; duty <= 255; duty += 5) {
      ledcWrite(PWM_CHANNELS[ch], duty);
      delay(5);
    }

    for (int duty = 255; duty >= 0; duty -= 5) {
      ledcWrite(PWM_CHANNELS[ch], duty);
      delay(5);
    }
    
    Serial.println("OK");
  }
  Serial.println("[OK] Test hoàn tất!\n");
}

// ===================== VÒNG LẶP CHÍNH =====================
void loop() {
  Blynk.run();  
  server.handleClient();

  static unsigned long lastCheck = 0;
  if (millis() - lastCheck > 30000) {
    lastCheck = millis();
    if (WiFi.status() != WL_CONNECTED) {
      Serial.println("[WARNING] Mất WiFi! Reconnecting...");
      digitalWrite(LED_BUILTIN, LOW);
      WiFi.reconnect();
    } else {
      digitalWrite(LED_BUILTIN, HIGH);

      if (!Blynk.connected()) {
        Serial.println("[WARNING] Mất kết nối Blynk! Reconnecting...");
        Blynk.connect();
      }
    }
  }
}

// ===================== WEB DASHBOARD =====================
void handleRoot() {
  String html = "<!DOCTYPE html><html><head>";
  html += "<meta charset='UTF-8'>";
  html += "<meta name='viewport' content='width=device-width, initial-scale=1.0'>";
  html += "<title>ESP32 PWM Control</title>";
  html += "<style>";
  html += "* {margin:0;padding:0;box-sizing:border-box;}";
  html += "body {font-family:'Segoe UI',Arial,sans-serif;background:linear-gradient(135deg,#667eea 0%,#764ba2 100%);";
  html += "min-height:100vh;padding:20px;}";
  html += ".container {max-width:900px;margin:auto;background:white;padding:30px;border-radius:20px;";
  html += "box-shadow:0 20px 60px rgba(0,0,0,0.3);}";
  html += "h1 {color:#333;text-align:center;margin-bottom:10px;font-size:2em;}";
  html += ".subtitle {text-align:center;color:#666;margin-bottom:30px;}";
  
  // Slider controls
  html += ".controls {margin:30px 0;}";
  html += ".control-item {background:#f8f9fa;padding:20px;border-radius:15px;margin-bottom:15px;}";
  html += ".control-header {display:flex;justify-content:space-between;align-items:center;margin-bottom:15px;}";
  html += ".ch-label {font-size:1.2em;font-weight:bold;color:#333;}";
  html += ".ch-value {font-size:1.5em;font-weight:bold;color:#667eea;}";
  html += ".slider-container {position:relative;}";
  html += ".slider {width:100%;height:15px;border-radius:10px;background:#ddd;outline:none;";
  html += "-webkit-appearance:none;appearance:none;}";
  html += ".slider::-webkit-slider-thumb {-webkit-appearance:none;appearance:none;width:30px;height:30px;";
  html += "border-radius:50%;background:#667eea;cursor:pointer;box-shadow:0 2px 5px rgba(0,0,0,0.3);}";
  html += ".slider::-moz-range-thumb {width:30px;height:30px;border-radius:50%;background:#667eea;";
  html += "cursor:pointer;border:none;box-shadow:0 2px 5px rgba(0,0,0,0.3);}";
  html += ".pwm-info {margin-top:10px;font-size:0.9em;color:#666;}";
  
  // Buttons
  html += ".btn-container {display:flex;gap:10px;margin-top:20px;}";
  html += ".btn {flex:1;padding:15px;border:none;border-radius:10px;font-size:1.1em;font-weight:bold;";
  html += "cursor:pointer;transition:all 0.3s;}";
  html += ".btn-stop {background:#f5576c;color:white;}";
  html += ".btn-stop:hover {background:#d63447;transform:scale(1.05);}";
  html += ".btn-max {background:#4CAF50;color:white;}";
  html += ".btn-max:hover {background:#45a049;transform:scale(1.05);}";
  
  html += ".info {background:#f8f9fa;padding:20px;border-radius:10px;margin-top:20px;}";
  html += ".info-row {display:flex;justify-content:space-between;padding:10px 0;border-bottom:1px solid #ddd;}";
  html += ".info-label {font-weight:600;color:#555;}";
  html += ".info-value {color:#667eea;font-family:monospace;}";
  html += ".blynk-status {padding:15px;background:#4CAF50;color:white;border-radius:10px;text-align:center;margin-bottom:20px;font-weight:bold;}";
  html += "</style>";
  html += "</head><body>";
  
  html += "<div class='container'>";

  html += "<div class='blynk-status'>📱 Blynk: " + String(Blynk.connected() ? "Connected ✅" : "Disconnected ❌") + "</div>";
  
  html += "<h1>HỆ THỐNG NHÀ THÔNG MINH</h1>";
  html += "<div class='subtitle'>5 Kênh Độc Lập Với Quản Lý Web + Blynk</div>";

  html += "<div class='controls'>";
  for (int i = 0; i < 5; i++) {
    int speed = channelSpeeds[i];
    int pwm = map(speed, 0, 100, 0, 255);
    
    html += "<div class='control-item'>";
    html += "<div class='control-header'>";
    html += "<div class='ch-label'>Channel " + String(i+1) + " <small>(GPIO " + String(CHANNEL_PINS[i]) + ")</small></div>";
    html += "<div class='ch-value' id='val" + String(i) + "'>" + String(speed) + "%</div>";
    html += "</div>";
    html += "<div class='slider-container'>";
    html += "<input type='range' min='0' max='100' value='" + String(speed) + "' class='slider' id='ch" + String(i) + "' ";
    html += "oninput=\"updateChannel(" + String(i) + ", this.value)\">";
    html += "</div>";
    html += "<div class='pwm-info'>PWM: <span id='pwm" + String(i) + "'>" + String(pwm) + "</span>/255 | Channel: " + String(PWM_CHANNELS[i]) + "</div>";
    html += "</div>";
  }
  html += "</div>";
  html += "<div class='btn-container'>";
  html += "<button class='btn btn-stop' onclick='stopAll()'>🛑 STOP ALL</button>";
  html += "<button class='btn btn-max' onclick='maxAll()'>⚡ MAX ALL</button>";
  html += "</div>";
  
  html += "<div class='info'>";
  html += "<div class='info-row'><span class='info-label'>API Key:</span><span class='info-value'>" + String(API_KEY) + "</span></div>";
  html += "<div class='info-row'><span class='info-label'>IP Address:</span><span class='info-value'>" + WiFi.localIP().toString() + "</span></div>";
  html += "<div class='info-row'><span class='info-label'>WiFi Signal:</span><span class='info-value'>" + String(WiFi.RSSI()) + " dBm</span></div>";
  html += "<div class='info-row'><span class='info-label'>Blynk Status:</span><span class='info-value'>" + String(Blynk.connected() ? "Connected" : "Disconnected") + "</span></div>";
  html += "<div class='info-row'><span class='info-label'>Uptime:</span><span class='info-value'>" + String(millis()/1000) + "s</span></div>";
  html += "<div class='info-row'><span class='info-label'>PWM Freq:</span><span class='info-value'>" + String(PWM_FREQ) + " Hz</span></div>";
  html += "</div>";
  
  html += "</div>";
  
  // JavaScript
  html += "<script>";
  html += "function updateChannel(ch, val) {";
  html += "  document.getElementById('val'+ch).textContent = val + '%';";
  html += "  document.getElementById('pwm'+ch).textContent = Math.round(val*255/100);";
  html += "  fetch('/channel?num='+(ch+1)+'&speed='+val+'&key=" + String(API_KEY) + "')";
  html += "    .then(r=>r.text()).then(d=>console.log(d)).catch(e=>console.error(e));";
  html += "}";
  html += "function stopAll() {";
  html += "  if(confirm('Tắt tất cả 5 channels?')) {";
  html += "    fetch('/allstop?key=" + String(API_KEY) + "')";
  html += "      .then(r=>r.text()).then(d=>{console.log(d);setTimeout(()=>location.reload(),500);})";
  html += "      .catch(e=>console.error(e));";
  html += "  }";
  html += "}";
  html += "function maxAll() {";
  html += "  if(confirm('Bật MAX tất cả 5 channels (100%)?')) {";
  html += "    for(let i=0;i<5;i++){";
  html += "      fetch('/channel?num='+(i+1)+'&speed=100&key=" + String(API_KEY) + "')";
  html += "        .then(r=>r.text()).then(d=>console.log(d)).catch(e=>console.error(e));";
  html += "    }";
  html += "    setTimeout(()=>location.reload(),500);";
  html += "  }";
  html += "}";
  html += "</script>";
  
  html += "</body></html>";
  
  server.send(200, "text/html", html);
}

// ===================== ĐIỀU KHIỂN 1 CHÂN =====================
void handleChannel() {
  // Kiểm tra API Key
  if (!server.hasArg("key") || server.arg("key") != API_KEY) {
    server.send(403, "text/plain", "ERROR: Invalid API Key");
    Serial.println("[SECURITY] ❌ Invalid Key");
    return;
  }

  if (!server.hasArg("num") || !server.hasArg("speed")) {
    server.send(400, "text/plain", "ERROR: Missing parameters");
    return;
  }
  
  int num = server.arg("num").toInt();
  int speed = server.arg("speed").toInt();

  if (num < 1 || num > 5) {
    server.send(400, "text/plain", "ERROR: Invalid channel (1-5)");
    return;
  }

  speed = constrain(speed, 0, 100);
  int idx = num - 1;

  channelSpeeds[idx] = speed;
  int pwmValue = map(speed, 0, 100, 0, 255);
  ledcWrite(PWM_CHANNELS[idx], pwmValue);

  if (Blynk.connected()) {
    Blynk.virtualWrite(V1 + idx, speed);
  }
  
  server.send(200, "text/plain", "OK: Ch" + String(num) + "=" + String(speed) + "%");
  
  Serial.printf("[CH%d] PWM Ch%d -> %d%% (duty=%d/255)\n", 
                num, PWM_CHANNELS[idx], speed, pwmValue);
}

// ===================== TẮT TẤT CẢ =====================
void handleAllStop() {
  if (!server.hasArg("key") || server.arg("key") != API_KEY) {
    server.send(403, "text/plain", "ERROR: Invalid API Key");
    return;
  }
  
  Serial.println("[ALL STOP] 🔴 Tắt tất cả");
  for (int i = 0; i < 5; i++) {
    channelSpeeds[i] = 0;
    ledcWrite(PWM_CHANNELS[i], 0);
    
    // Đồng bộ lên Blynk
    if (Blynk.connected()) {
      Blynk.virtualWrite(V1 + i, 0);
    }
    
    Serial.printf("    Chân %d (PWM Ch %d) -> 0%%\n", i+1, PWM_CHANNELS[i]);
  }
  
  server.send(200, "text/plain", "OK: All stopped");
}

// ===================== TRẠNG THÁI JSON =====================
void handleStatus() {
  String json = "{";
  json += "\"channels\":[";
  for (int i = 0; i < 5; i++) {
    json += "{";
    json += "\"num\":" + String(i+1) + ",";
    json += "\"speed\":" + String(channelSpeeds[i]) + ",";
    json += "\"pwm\":" + String(map(channelSpeeds[i], 0, 100, 0, 255)) + ",";
    json += "\"gpio\":" + String(CHANNEL_PINS[i]) + ",";
    json += "\"pwm_ch\":" + String(PWM_CHANNELS[i]);
    json += "}";
    if (i < 4) json += ",";
  }
  json += "],";
  json += "\"blynk_connected\":" + String(Blynk.connected() ? "true" : "false") + ",";
  json += "\"ip\":\"" + WiFi.localIP().toString() + "\",";
  json += "\"rssi\":" + String(WiFi.RSSI()) + ",";
  json += "\"uptime\":" + String(millis()/1000);
  json += "}";
  
  server.send(200, "application/json", json);
}

// ===================== 404 =====================
void handleNotFound() {
  String msg = "404: Not Found\n\n";
  msg += "Available endpoints:\n";
  msg += "  GET /          - Web Dashboard\n";
  msg += "  GET /channel   - Control (params: num=1-5, speed=0-100, key)\n";
  msg += "  GET /allstop   - Stop all (params: key)\n";
  msg += "  GET /status    - JSON status\n\n";
  msg += "Example:\n";
  msg += "  http://" + WiFi.localIP().toString() + "/channel?num=1&speed=50&key=123456\n";
  
  server.send(404, "text/plain", msg);
  Serial.printf("[404] %s\n", server.uri().c_str());
}