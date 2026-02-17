import os
import json
import time
import re
import threading
import requests
import uuid
from queue import Queue

import cv2
import numpy as np
import sounddevice as sd
import speech_recognition as sr
from gtts import gTTS
import pygame

import mediapipe as mp
from mediapipe.tasks import python
from mediapipe.tasks.python import vision

from PIL import Image

# PyQt5
from PyQt5.QtWidgets import (
    QApplication, QWidget, QLabel, QPushButton,
    QVBoxLayout, QHBoxLayout, QGridLayout,
    QGroupBox, QProgressBar, QDialog,
    QLineEdit, QFormLayout, QMessageBox
)
from PyQt5.QtGui import QPixmap, QImage, QFont, QColor
from PyQt5.QtCore import Qt, QTimer, pyqtSignal, QObject
import sys

# ChatGPT
try:
    from openai import OpenAI
    OPENAI_AVAILABLE = True
except ImportError:
    OPENAI_AVAILABLE = False
    print("⚠️  OpenAI không có - cài: pip install openai")

# ===================== PYGAME & TTS =====================
pygame.mixer.init()

_speak_queue = Queue()
_speak_lock = threading.Lock()
is_speaking = False
microphone_active = True


def _speak_worker():
    global is_speaking, microphone_active
    while True:
        text = _speak_queue.get()
        if text is None:
            break
        try:
            with _speak_lock:
                is_speaking = True
                microphone_active = False

                fname = f"bot_{uuid.uuid4()}.mp3"
                tts = gTTS(text=text, lang="vi")
                tts.save(fname)

                pygame.mixer.music.load(fname)
                pygame.mixer.music.play()

                while pygame.mixer.music.get_busy():
                    time.sleep(0.05)

                pygame.mixer.music.unload()
                time.sleep(0.2)

                for _ in range(3):
                    try:
                        if os.path.exists(fname):
                            os.remove(fname)
                        break
                    except Exception:
                        time.sleep(0.1)

                is_speaking = False
                microphone_active = True
        except Exception as e:
            print("Lỗi TTS:", e)
            is_speaking = False
            microphone_active = True
        _speak_queue.task_done()


threading.Thread(target=_speak_worker, daemon=True).start()


def speak(text: str):
    print("BOT:", text)
    _speak_queue.put(text)


# ===================== SPEECH RECOGNITION =====================
def recognize_from_mic(timeout=5):
    while is_speaking:
        time.sleep(0.05)

    time.sleep(0.5)

    if not microphone_active:
        return ""

    fs = 16000
    duration = timeout

    try:
        audio_data = sd.rec(int(duration * fs), samplerate=fs, channels=1, dtype='int16')
        sd.wait()

        r = sr.Recognizer()
        r.energy_threshold = 4000
        r.dynamic_energy_threshold = True

        audio = sr.AudioData(audio_data.tobytes(), fs, 2)
        text = r.recognize_google(audio, language="vi-VN")
        return text.lower()
    except sr.UnknownValueError:
        return ""
    except Exception as e:
        print(f"Lỗi nhận diện: {e}")
        return ""


# ===================== CONFIG FILE =====================
CONFIG_FILE = "config.json"
DEFAULT_CFG = {
    "esp32_ip": "192.168.1.50",
    "esp32_key": "123456",
    "hold_time": 3.0,
    "stable_frames": 12,
    "cooldown": 1.0,
    "camera_index": 0,
    "timeout_http": 0.5,
    "speed_min_distance": 20,
    "speed_max_distance": 200,
    "min_hand_size": 0.15
}

DEVICE_NAMES = {
    1: "đèn tầng 1",
    2: "đèn tầng 2",
    3: "quạn",
    4: "thông gió",
    5: "máy lạnh"
}


def load_config():
    if not os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(DEFAULT_CFG, f, indent=2)
    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    for k, v in DEFAULT_CFG.items():
        cfg.setdefault(k, v)
    return cfg


def save_config(cfg):
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)


cfg = load_config()

# ===================== OPENAI CLIENT =====================
openai_client = None
if OPENAI_AVAILABLE and cfg.get("openai_api_key", "").startswith("sk-"):
    try:
        openai_client = OpenAI(api_key=cfg["openai_api_key"])
        print("✅ OpenAI client khởi tạo thành công")
    except Exception as e:
        print(f"❌ Lỗi khởi tạo OpenAI: {e}")
else:
    print("ℹ️  ChatGPT chưa cấu hình - thêm API key vào Settings")

# ===================== APP STATE =====================
running = True
MODEL_PATH = "hand_landmarker.task"

channel_states = [False, False, False, False, False]
channel_speeds = [0, 0, 0, 0, 0]
left_hand_target = 0
system_activated = False


# ===================== HTTP SEND =====================
def send_channel_pwm(channel: int, speed: int):
    ip = cfg["esp32_ip"]
    key = cfg["esp32_key"]
    try:
        requests.get(
            f"http://{ip}/channel",
            params={"num": channel, "speed": speed, "key": key},
            timeout=float(cfg.get("timeout_http", 0.5))
        )
        return True
    except Exception as e:
        print(f"ESP32 error (channel {channel}):", e)
        return False


def send_all_stop():
    ip = cfg["esp32_ip"]
    key = cfg["esp32_key"]
    try:
        requests.get(
            f"http://{ip}/allstop",
            params={"key": key},
            timeout=float(cfg.get("timeout_http", 0.5))
        )
        return True
    except Exception as e:
        print("ESP32 error (all stop):", e)
        return False


def toggle_channel(channel: int):
    global channel_states, channel_speeds
    idx = channel - 1

    if channel_states[idx]:
        if send_channel_pwm(channel, 0):
            channel_states[idx] = False
            channel_speeds[idx] = 0
            return True, False
    else:
        if send_channel_pwm(channel, 100):
            channel_states[idx] = True
            channel_speeds[idx] = 100
            return True, True

    return False, channel_states[idx]


def update_channel_speed(channel: int, speed: int):
    global channel_speeds
    idx = channel - 1

    if not channel_states[idx]:
        return False

    if send_channel_pwm(channel, speed):
        channel_speeds[idx] = speed
        return True
    return False


# ===================== FINGER COUNT =====================
def count_fingers_no_thumb(hand_landmarks):
    tips = [8, 12, 16, 20]
    pips = [6, 10, 14, 18]
    fingers = 0
    for tip, pip in zip(tips, pips):
        if hand_landmarks[tip].y < hand_landmarks[pip].y:
            fingers += 1
    return fingers


def count_fingers_with_thumb(hand_landmarks, handedness_label: str):
    fingers = count_fingers_no_thumb(hand_landmarks)
    thumb_tip = hand_landmarks[4]
    thumb_ip = hand_landmarks[3]

    if handedness_label.lower() == "right":
        if thumb_tip.x > thumb_ip.x:
            fingers += 1
    else:
        if thumb_tip.x < thumb_ip.x:
            fingers += 1

    fingers = max(0, min(5, fingers))
    return fingers


# ===================== STABILITY FILTER =====================
class StableGestureFilter:
    def __init__(self, stable_frames=12, hold_time=3.0, cooldown=1.0):
        self.stable_frames = stable_frames
        self.hold_time = hold_time
        self.cooldown = cooldown
        self.last_seen = None
        self.same_count = 0
        self.start_time = 0.0
        self.last_fire_time = 0.0

    def update(self, value):
        now = time.time()
        if value != self.last_seen:
            self.last_seen = value
            self.same_count = 1
            self.start_time = now
            return (False, value, 0.0)

        self.same_count += 1
        elapsed = now - self.start_time
        held = elapsed >= self.hold_time
        stable = self.same_count >= self.stable_frames
        cooled = (now - self.last_fire_time) >= self.cooldown

        progress = min(elapsed / self.hold_time, 1.0) if stable else 0.0

        if stable and held and cooled:
            self.last_fire_time = now
            return (True, value, 1.0)

        return (False, value, progress)


right_filter = StableGestureFilter(
    stable_frames=int(cfg["stable_frames"]),
    hold_time=float(cfg["hold_time"]),
    cooldown=float(cfg["cooldown"])
)


# ===================== PYQT5 SIGNAL BRIDGE =====================
# All UI updates from background threads must go through signals.
class UISignals(QObject):
    update_camera = pyqtSignal(object)          # QPixmap
    update_status = pyqtSignal(str)             # action text
    update_right_count = pyqtSignal(int)
    update_speed = pyqtSignal(int)
    update_voice_status = pyqtSignal(str)
    update_hold_progress = pyqtSignal(float)    # 0.0 – 1.0
    update_channel_ui = pyqtSignal()


ui_signals = UISignals()


# ===================== SETTINGS DIALOG =====================
class SettingsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("⚙️ Cài đặt")
        self.setFixedSize(420, 520)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.ip_edit = QLineEdit(cfg.get("esp32_ip", ""))
        form.addRow("ESP32 IP:", self.ip_edit)

        self.key_edit = QLineEdit(cfg.get("esp32_key", ""))
        form.addRow("ESP32 API Key:", self.key_edit)

        self.openai_edit = QLineEdit(cfg.get("openai_api_key", ""))
        self.openai_edit.setEchoMode(QLineEdit.Password)
        form.addRow("OpenAI API Key:", self.openai_edit)

        self.hold_edit = QLineEdit(str(cfg.get("hold_time", 3.0)))
        form.addRow("Hold Time (s):", self.hold_edit)

        self.frames_edit = QLineEdit(str(cfg.get("stable_frames", 12)))
        form.addRow("Stable Frames:", self.frames_edit)

        self.cooldown_edit = QLineEdit(str(cfg.get("cooldown", 1.0)))
        form.addRow("Cooldown (s):", self.cooldown_edit)

        layout.addLayout(form)

        btn = QPushButton("Lưu")
        btn.setFixedHeight(36)
        btn.clicked.connect(self._save)
        layout.addWidget(btn)

    def _save(self):
        global openai_client
        try:
            cfg["esp32_ip"] = self.ip_edit.text().strip()
            cfg["esp32_key"] = self.key_edit.text().strip()
            cfg["openai_api_key"] = self.openai_edit.text().strip()
            cfg["hold_time"] = float(self.hold_edit.text())
            cfg["stable_frames"] = int(self.frames_edit.text())
            cfg["cooldown"] = float(self.cooldown_edit.text())
            save_config(cfg)

            if OPENAI_AVAILABLE and cfg["openai_api_key"].startswith("sk-"):
                try:
                    openai_client = OpenAI(api_key=cfg["openai_api_key"])
                    print("✅ OpenAI client đã cập nhật")
                except Exception:
                    openai_client = None

            QMessageBox.information(self, "OK", "Đã lưu cấu hình.")
            self.accept()
        except Exception:
            QMessageBox.critical(self, "Lỗi", "Cấu hình không hợp lệ.")


# ===================== MAIN WINDOW =====================
class MainWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"Hand PWM Toggle | IP: {cfg['esp32_ip']}")
        self.setFixedSize(540, 960)
        self._build_ui()
        self._connect_signals()

    # ---------- build UI ----------
    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(4)

        # --- title ---
        title = QLabel("HỆ THỐNG NHÀ THÔNG MINH")
        title.setFont(QFont("Arial", 16, QFont.Bold))
        title.setAlignment(Qt.AlignCenter)
        root.addWidget(title)

        hint = QLabel("(Giữ 3s để xác nhận)")
        hint.setFont(QFont("Arial", 9))
        hint.setAlignment(Qt.AlignCenter)
        hint.setStyleSheet("color: gray;")
        root.addWidget(hint)

        # --- camera ---
        self.camera_label = QLabel()
        self.camera_label.setFixedSize(480, 360)
        self.camera_label.setAlignment(Qt.AlignCenter)
        self.camera_label.setStyleSheet("background: #111;")
        root.addWidget(self.camera_label, alignment=Qt.AlignCenter)

        # --- hold progress ---
        progress_row = QHBoxLayout()
        progress_row.setAlignment(Qt.AlignCenter)
        progress_row.addWidget(QLabel("Giữ:"))
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setFixedWidth(200)
        self.progress_bar.setFixedHeight(18)
        progress_row.addWidget(self.progress_bar)
        root.addLayout(progress_row)

        # --- status text ---
        self.status_label = QLabel("Sẵn sàng.")
        self.status_label.setFont(QFont("Arial", 11))
        self.status_label.setAlignment(Qt.AlignCenter)
        self.status_label.setStyleSheet("color: blue;")
        root.addWidget(self.status_label)

        # --- voice status ---
        self.voice_label = QLabel("🎤 Voice: Chờ...")
        self.voice_label.setFont(QFont("Arial", 11))
        self.voice_label.setAlignment(Qt.AlignCenter)
        self.voice_label.setStyleSheet("color: green;")
        root.addWidget(self.voice_label)

        # --- finger / speed row ---
        info_row = QHBoxLayout()
        info_row.setAlignment(Qt.AlignCenter)

        info_row.addWidget(QLabel("Tay phải:"))
        self.right_count_label = QLabel("0")
        self.right_count_label.setFont(QFont("Arial", 16, QFont.Bold))
        self.right_count_label.setStyleSheet("color: green;")
        info_row.addWidget(self.right_count_label)

        info_row.addSpacing(24)

        info_row.addWidget(QLabel("Tay trái:"))
        self.speed_label = QLabel("0")
        self.speed_label.setFont(QFont("Arial", 18, QFont.Bold))
        self.speed_label.setStyleSheet("color: purple;")
        info_row.addWidget(self.speed_label)
        info_row.addWidget(QLabel("%"))

        root.addLayout(info_row)

        # --- channel status group ---
        group = QGroupBox("Trạng thái thiết bị")
        grid = QGridLayout(group)
        self.channel_labels = []
        for i in range(5):
            device_name = DEVICE_NAMES.get(i + 1, f"Chân {i + 1}")
            lbl = QLabel(f"{device_name.capitalize()}: OFF")
            lbl.setFont(QFont("Arial", 10))
            lbl.setStyleSheet("color: gray;")
            lbl.setFixedWidth(180)
            grid.addWidget(lbl, i // 2, i % 2, 1, 1)
            self.channel_labels.append(lbl)
        root.addWidget(group)

        # --- buttons ---
        stop_btn = QPushButton("TẮT TẤT CẢ")
        stop_btn.setFixedHeight(44)
        stop_btn.setStyleSheet(
            "QPushButton { background-color: #d32f2f; color: white; "
            "font-size: 14px; font-weight: bold; border-radius: 6px; } "
            "QPushButton:hover { background-color: #b71c1c; }"
        )
        stop_btn.clicked.connect(self._all_stop)
        root.addWidget(stop_btn)

        settings_btn = QPushButton("⚙️ Cài đặt")
        settings_btn.setFixedHeight(34)
        settings_btn.clicked.connect(self._open_settings)
        root.addWidget(settings_btn)

    # ---------- connect signals ----------
    def _connect_signals(self):
        ui_signals.update_camera.connect(self._on_camera)
        ui_signals.update_status.connect(self._on_status)
        ui_signals.update_right_count.connect(self._on_right_count)
        ui_signals.update_speed.connect(self._on_speed)
        ui_signals.update_voice_status.connect(self._on_voice_status)
        ui_signals.update_hold_progress.connect(self._on_hold_progress)
        ui_signals.update_channel_ui.connect(self._on_channel_ui)

    # ---------- slot implementations ----------
    def _on_camera(self, pixmap: QPixmap):
        self.camera_label.setPixmap(pixmap)

    def _on_status(self, text: str):
        self.status_label.setText(text)

    def _on_right_count(self, v: int):
        self.right_count_label.setText(str(v))

    def _on_speed(self, v: int):
        self.speed_label.setText(str(v))

    def _on_voice_status(self, text: str):
        self.voice_label.setText(text)

    def _on_hold_progress(self, p: float):
        self.progress_bar.setValue(int(p * 100))

    def _on_channel_ui(self):
        for i in range(5):
            is_on = channel_states[i]
            speed = channel_speeds[i]
            device_name = DEVICE_NAMES.get(i + 1, f"Chân {i + 1}")

            if is_on:
                self.channel_labels[i].setText(f"{device_name.capitalize()}: {speed}% ●")
                self.channel_labels[i].setStyleSheet("color: green; font-weight: bold;")
            else:
                self.channel_labels[i].setText(f"{device_name.capitalize()}: OFF")
                self.channel_labels[i].setStyleSheet("color: gray; font-weight: normal;")

    # ---------- button callbacks ----------
    def _all_stop(self):
        global channel_states, channel_speeds
        if send_all_stop():
            for i in range(5):
                channel_states[i] = False
                channel_speeds[i] = 0
            self._on_channel_ui()
            self.status_label.setText("Đã tắt tất cả thiết bị")

    def _open_settings(self):
        dlg = SettingsDialog(self)
        dlg.exec_()
        self.setWindowTitle(f"Hand PWM Toggle | IP: {cfg['esp32_ip']}")

    # ---------- close event ----------
    def closeEvent(self, event):
        global running
        running = False
        event.accept()


# ===================== HAND TRACKING LOOP =====================
def hand_tracking_loop():
    global running, left_hand_target, channel_states, channel_speeds, system_activated

    if not os.path.exists(MODEL_PATH):
        ui_signals.update_status.emit(f"Thiếu model: {MODEL_PATH}")
        return

    base_options = python.BaseOptions(model_asset_path=MODEL_PATH)
    options = vision.HandLandmarkerOptions(
        base_options=base_options,
        running_mode=vision.RunningMode.VIDEO,
        num_hands=2
    )
    detector = vision.HandLandmarker.create_from_options(options)

    cap = cv2.VideoCapture(int(cfg.get("camera_index", 0)))
    if not cap.isOpened():
        ui_signals.update_status.emit("Không mở được camera.")
        return

    frame_idx = 0
    last_speed_sent = {}
    stable_speed = -1
    stable_speed_start = 0
    speed_hold_threshold = 2.0
    min_hand_size = float(cfg.get("min_hand_size", 0.15))

    while running:
        ret, frame = cap.read()
        if not ret:
            break

        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)

        result = detector.detect_for_video(mp_image, frame_idx)
        frame_idx += 1

        right_count = 0
        left_speed = None
        h, w, _ = frame.shape

        if result.hand_landmarks and result.handedness:
            for i, hand_lms in enumerate(result.hand_landmarks):
                handed = result.handedness[i][0].category_name

                wrist = hand_lms[0]
                middle_mcp = hand_lms[9]
                hand_size = np.sqrt((wrist.x - middle_mcp.x) ** 2 + (wrist.y - middle_mcp.y) ** 2)

                if hand_size < min_hand_size:
                    for lm in hand_lms:
                        x, y = int(lm.x * w), int(lm.y * h)
                        cv2.circle(frame, (x, y), 3, (128, 128, 128), -1)
                    cv2.putText(frame, "TOO FAR",
                                (int(wrist.x * w), int(wrist.y * h) - 20),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.5, (128, 128, 128), 1)
                    continue

                fingers = count_fingers_with_thumb(hand_lms, handed)

                if handed.lower() == "right":
                    if not system_activated:
                        for lm in hand_lms:
                            x, y = int(lm.x * w), int(lm.y * h)
                            cv2.circle(frame, (x, y), 3, (0, 255, 255), -1)
                        cv2.putText(frame, f"Right: {fingers} (INACTIVE)",
                                    (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 2)
                        continue

                    right_count = fingers
                    fire, val, progress = right_filter.update(fingers)

                    ui_signals.update_hold_progress.emit(progress)

                    if fire and 1 <= val <= 5:
                        ok, new_state = toggle_channel(val)
                        if ok:
                            device = DEVICE_NAMES.get(val, f"Chân {val}")
                            state_text = "BẬT" if new_state else "TẮT"
                            ui_signals.update_status.emit(f"✅ {device.upper()}: {state_text}")
                            ui_signals.update_channel_ui.emit()
                        else:
                            ui_signals.update_status.emit(f"❌ ESP32 lỗi - Chân {val}")

                    for lm in hand_lms:
                        x, y = int(lm.x * w), int(lm.y * h)
                        cv2.circle(frame, (x, y), 3, (0, 255, 0), -1)
                    cv2.putText(frame, f"Right: {fingers}",
                                (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 0), 2)

                elif handed.lower() == "left" and len(hand_lms) >= 20:
                    if not system_activated:
                        for lm in hand_lms:
                            x, y = int(lm.x * w), int(lm.y * h)
                            cv2.circle(frame, (x, y), 3, (0, 255, 255), -1)
                        continue

                    thumb_tip = hand_lms[4]
                    index_tip = hand_lms[8]
                    thumb_x, thumb_y = thumb_tip.x * w, thumb_tip.y * h
                    index_x, index_y = index_tip.x * w, index_tip.y * h

                    distance = np.sqrt((index_x - thumb_x) ** 2 + (index_y - thumb_y) ** 2)
                    min_dist = cfg.get("speed_min_distance", 20)
                    max_dist = cfg.get("speed_max_distance", 200)

                    if distance < min_dist:
                        speed = 0
                    elif distance > max_dist:
                        speed = 100
                    else:
                        speed = int(((distance - min_dist) / (max_dist - min_dist)) * 100)

                    speed = max(0, min(100, speed))
                    left_speed = speed

                    cv2.line(frame, (int(thumb_x), int(thumb_y)),
                             (int(index_x), int(index_y)), (255, 0, 255), 2)
                    cv2.circle(frame, (int(thumb_x), int(thumb_y)), 8, (0, 255, 255), -1)
                    cv2.circle(frame, (int(index_x), int(index_y)), 8, (0, 255, 255), -1)

                    for lm in hand_lms:
                        x, y = int(lm.x * w), int(lm.y * h)
                        cv2.circle(frame, (x, y), 3, (0, 255, 0), -1)

            if system_activated:
                ui_signals.update_right_count.emit(right_count)

        if left_speed is not None and system_activated:
            ui_signals.update_speed.emit(left_speed)

            active_channels = [i + 1 for i in range(5) if channel_states[i]]

            if len(active_channels) > 0:
                target = active_channels[-1]
                left_hand_target = target

                now = time.time()
                if abs(left_speed - stable_speed) <= 5:
                    if stable_speed_start == 0:
                        stable_speed_start = now

                    held_time = now - stable_speed_start
                    if held_time >= speed_hold_threshold:
                        last_sent = last_speed_sent.get(target, -1)
                        if abs(left_speed - last_sent) >= 3:
                            if update_channel_speed(target, left_speed):
                                last_speed_sent[target] = left_speed
                                device = DEVICE_NAMES.get(target, f"Chân {target}")
                                ui_signals.update_status.emit(f"⚡ {device.upper()}: {left_speed}%")
                                ui_signals.update_channel_ui.emit()
                        stable_speed_start = now
                else:
                    stable_speed = left_speed
                    stable_speed_start = now
            else:
                left_hand_target = 0
        else:
            if system_activated:
                ui_signals.update_speed.emit(0)
            left_hand_target = 0

        # --- overlay text ---
        if not system_activated:
            cv2.putText(frame, "WAITING FOR 'HELLO BOSS'...",
                        (20, h - 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2)
        else:
            cv2.putText(frame, "SYSTEM - READY",
                        (20, h - 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)

        # --- convert BGR frame → QPixmap and emit ---
        rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        h_f, w_f, _ = rgb_frame.shape
        qimg = QImage(rgb_frame.data, w_f, h_f, w_f * 3, QImage.Format_RGB888).copy()
        pixmap = QPixmap.fromImage(qimg).scaled(480, 360, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        ui_signals.update_camera.emit(pixmap)

    cap.release()


# ===================== VOICE CONTROL LOOP =====================
def voice_control_loop():
    global running, channel_states, channel_speeds, openai_client, system_activated
    state = "waiting_for_hello"
    gpt_mode = False

    bot_phrases = [
        "tôi không hiểu", "xin chào", "sẵn sàng", "đã bật", "đã tắt",
        "tạm biệt", "đã thoát", "chức năng chatgpt", "tôi đang bận",
        "xin lỗi", "hết thời gian", "kích hoạt", "hệ thống"
    ]

    COMMAND_TIMEOUT = 20.0
    command_start_time = 0

    while running:
        try:
            if state == "waiting_for_hello":
                ui_signals.update_voice_status.emit("🎤 Chờ 'Hello boss' để kích hoạt...")
                text = recognize_from_mic(timeout=5)

                if any(phrase in text for phrase in bot_phrases):
                    continue

                if "hello boss" in text:
                    system_activated = True
                    state = "listening_for_command"
                    command_start_time = time.time()
                    speak("Xin chào, hệ thống đã kích hoạt. Tôi sẵn sàng nhận lệnh giọng nói và cử chỉ tay")
                    ui_signals.update_voice_status.emit("✅ HỆ THỐNG KÍCH HOẠT (20s)")

            elif state == "listening_for_command":
                elapsed = time.time() - command_start_time
                remaining = COMMAND_TIMEOUT - elapsed

                if remaining <= 0:
                    speak("Hết thời gian chờ, tắt hệ thống")
                    system_activated = False
                    state = "waiting_for_hello"
                    ui_signals.update_voice_status.emit("⏰ Timeout - Chờ 'Hello boss'")
                    continue

                ui_signals.update_voice_status.emit(f"🎤 Sẵn sàng ({int(remaining)}s)")

                text = recognize_from_mic(timeout=3)

                if any(phrase in text for phrase in bot_phrases):
                    continue

                if not text.strip():
                    continue

                if text:
                    print(f"Lệnh: {text}")

                    # --- ChatGPT mode ---
                    if "chế độ thông minh" in text:
                        command_start_time = time.time()

                        if openai_client is None:
                            speak("Chức năng ChatGPT chưa được cấu hình. Vui lòng thêm API key trong cài đặt.")
                            ui_signals.update_voice_status.emit("❌ ChatGPT chưa cấu hình")
                            continue

                        gpt_mode = True
                        speak("Đã bật chế độ thông minh. Bạn có thể hỏi bất cứ điều gì. Nói 'thoát' để quay lại.")
                        ui_signals.update_voice_status.emit("🧠 Chế độ thông minh")

                        while gpt_mode and running:
                            while is_speaking:
                                time.sleep(0.05)

                            try:
                                user_input = recognize_from_mic(timeout=8)

                                if any(phrase in user_input for phrase in bot_phrases):
                                    continue

                                if not user_input.strip():
                                    continue

                                print(f"YOU (GPT): {user_input}")

                                if any(x in user_input for x in ["thoát", "kết thúc", "dừng", "quay lại"]):
                                    speak("Đã thoát chế độ thông minh")
                                    ui_signals.update_voice_status.emit("🎤 Sẵn sàng nhận lệnh")
                                    command_start_time = time.time()
                                    gpt_mode = False
                                    break

                                try:
                                    response = openai_client.chat.completions.create(
                                        model="gpt-4o-mini",
                                        messages=[
                                            {"role": "system",
                                             "content": "Bạn là trợ lý thông minh, trả lời ngắn gọn bằng tiếng Việt."},
                                            {"role": "user", "content": user_input}
                                        ],
                                        temperature=0.7,
                                        max_tokens=300
                                    )
                                    bot_reply = response.choices[0].message.content
                                    print(f"GPT: {bot_reply}")
                                    speak(bot_reply)

                                except Exception as e:
                                    print(f"Lỗi ChatGPT: {e}")
                                    speak("Xin lỗi, tôi đang bận. Vui lòng thử lại.")

                            except Exception as e:
                                print(f"Lỗi nghe (GPT mode): {e}")

                        continue

                    # --- device on ---
                    device_found = False
                    for channel, device_name in DEVICE_NAMES.items():
                        if f"mở {device_name}" in text or f"bật {device_name}" in text:
                            command_start_time = time.time()
                            if not channel_states[channel - 1]:
                                ok, new_state = toggle_channel(channel)
                                if ok:
                                    speak(f"Đã bật {device_name}")
                                    ui_signals.update_voice_status.emit(f"✅ {device_name.upper()}: BẬT")
                                    ui_signals.update_channel_ui.emit()
                            else:
                                speak(f"{device_name.capitalize()} đã bật rồi")
                            device_found = True
                            break

                    # --- device off ---
                    if not device_found:
                        for channel, device_name in DEVICE_NAMES.items():
                            if f"tắt {device_name}" in text:
                                command_start_time = time.time()
                                if channel_states[channel - 1]:
                                    ok, new_state = toggle_channel(channel)
                                    if ok:
                                        speak(f"Đã tắt {device_name}")
                                        ui_signals.update_voice_status.emit(f"⭕ {device_name.upper()}: TẮT")
                                        ui_signals.update_channel_ui.emit()
                                else:
                                    speak(f"{device_name.capitalize()} đã tắt rồi")
                                device_found = True
                                break

                    # --- set speed ---
                    if not device_found:
                        for channel, device_name in DEVICE_NAMES.items():
                            match = re.search(rf'tốc độ {device_name} (?:là |lên )?(\d+)', text)
                            if not match:
                                match = re.search(rf'đặt {device_name} ở (\d+)', text)
                            if not match:
                                match = re.search(rf'{device_name} tốc độ (\d+)', text)

                            if match:
                                command_start_time = time.time()
                                speed = max(0, min(100, int(match.group(1))))

                                if not channel_states[channel - 1]:
                                    toggle_channel(channel)

                                if update_channel_speed(channel, speed):
                                    speak(f"{device_name.capitalize()} tốc độ {speed} phần trăm")
                                    ui_signals.update_voice_status.emit(f"⚡ {device_name.upper()}: {speed}%")
                                    ui_signals.update_channel_ui.emit()
                                device_found = True
                                break

                    # --- all stop ---
                    if "tắt tất cả" in text or "tắt hết" in text:
                        command_start_time = time.time()
                        if send_all_stop():
                            for i in range(5):
                                channel_states[i] = False
                                channel_speeds[i] = 0
                            speak("Đã tắt tất cả")
                            ui_signals.update_voice_status.emit("⭕ Tất cả TẮT")
                            ui_signals.update_channel_ui.emit()
                        device_found = True

                    # --- bye ---
                    if "dừng" in text or "tạm biệt" in text:
                        speak("Tạm biệt, hệ thống đã tắt")
                        system_activated = False
                        state = "waiting_for_hello"
                        ui_signals.update_voice_status.emit("💤 Hệ thống đã tắt")
                        device_found = True
                        continue

                    if not device_found and text.strip() and len(text) > 5:
                        print(f"⚠️  Không nhận diện: {text}")

        except Exception as e:
            print(f"Lỗi voice: {e}")
            time.sleep(0.5)


# ===================== ENTRY POINT =====================
if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()

    # start background threads
    hand_thread = threading.Thread(target=hand_tracking_loop, daemon=True)
    hand_thread.start()

    voice_thread = threading.Thread(target=voice_control_loop, daemon=True)
    voice_thread.start()

    sys.exit(app.exec_())