import os
import json
import time
import threading
import requests
import tkinter as tk
from tkinter import ttk, messagebox
from PIL import Image, ImageTk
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
                
                os.remove(fname)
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
    
    if not microphone_active:
        return ""
    
    fs = 16000
    duration = timeout
    
    try:
        audio_data = sd.rec(int(duration * fs), samplerate=fs, channels=1, dtype='int16')
        sd.wait()
        
        r = sr.Recognizer()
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
    "hold_time": 3.0,  # 3 giây để xác nhận
    "stable_frames": 12,
    "cooldown": 1.0,
    "camera_index": 0,
    "timeout_http": 0.5,
    "speed_min_distance": 20,
    "speed_max_distance": 200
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

current_action_text = None
right_count_var = None
speed_var = None
voice_status_var = None
hold_progress_var = None

# Trạng thái bật/tắt của 5 chân (True=ON, False=OFF)
channel_states = [False, False, False, False, False]
# Tốc độ PWM của mỗi chân (0-100%)
channel_speeds = [0, 0, 0, 0, 0]
# Chân nào đang được điều khiển bởi tay trái (0=không có)
left_hand_target = 0

# ===================== HTTP SEND =====================
def send_channel_pwm(channel: int, speed: int):
    """Gửi lệnh PWM cho 1 chân (channel: 1-5, speed: 0-100)"""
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
    """Tắt tất cả các chân"""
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
    """Bật/tắt 1 chân (toggle mode)"""
    global channel_states, channel_speeds
    idx = channel - 1
    
    if channel_states[idx]:
        # Đang BẬT → TẮT
        if send_channel_pwm(channel, 0):
            channel_states[idx] = False
            channel_speeds[idx] = 0
            return True, False
    else:
        # Đang TẮT → BẬT (100%)
        if send_channel_pwm(channel, 100):
            channel_states[idx] = True
            channel_speeds[idx] = 100
            return True, True
    
    return False, channel_states[idx]

def update_channel_speed(channel: int, speed: int):
    """Cập nhật PWM cho chân đang BẬT"""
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

# ===================== STABILITY FILTER (3 giây) =====================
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

# ===================== HAND TRACKING LOOP =====================
def hand_tracking_loop(camera_label, set_status_text, set_right_count, set_speed_value, 
                       update_channel_ui, set_hold_progress):
    global running, left_hand_target, channel_states, channel_speeds

    if not os.path.exists(MODEL_PATH):
        set_status_text(f"Thiếu model: {MODEL_PATH}")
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
        set_status_text("Không mở được camera.")
        return

    frame_idx = 0
    last_speed_sent = {}
    stable_speed = -1
    stable_speed_start = 0
    speed_hold_threshold = 2.0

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
                fingers = count_fingers_with_thumb(hand_lms, handed)

                # TAY PHẢI: Toggle chân (giữ 3s)
                if handed.lower() == "right":
                    right_count = fingers
                    fire, val, progress = right_filter.update(fingers)
                    
                    set_hold_progress(progress)
                    
                    if fire and 1 <= val <= 5:
                        ok, new_state = toggle_channel(val)
                        if ok:
                            state_text = "BẬT" if new_state else "TẮT"
                            set_status_text(f"✅ Chân {val}: {state_text}")
                            update_channel_ui()
                        else:
                            set_status_text(f"❌ ESP32 lỗi - Chân {val}")

                # TAY TRÁI: Điều khiển PWM
                elif handed.lower() == "left" and len(hand_lms) >= 20:
                    thumb_tip = hand_lms[4]
                    index_tip = hand_lms[8]
                    thumb_x, thumb_y = thumb_tip.x * w, thumb_tip.y * h
                    index_x, index_y = index_tip.x * w, index_tip.y * h
                    
                    distance = np.sqrt((index_x - thumb_x)**2 + (index_y - thumb_y)**2)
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
                    
                    # Vẽ line
                    cv2.line(frame, (int(thumb_x), int(thumb_y)), 
                            (int(index_x), int(index_y)), (255, 0, 255), 2)
                    cv2.circle(frame, (int(thumb_x), int(thumb_y)), 8, (0, 255, 255), -1)
                    cv2.circle(frame, (int(index_x), int(index_y)), 8, (0, 255, 255), -1)

                # Vẽ landmarks
                for lm in hand_lms:
                    x, y = int(lm.x * w), int(lm.y * h)
                    cv2.circle(frame, (x, y), 3, (0, 255, 0), -1)

                # Chỉ hiển thị text cho tay phải
                if handed.lower() == "right":
                    cv2.putText(frame, f"Right: {fingers}",
                        (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 255), 2)

            set_right_count(right_count)

        # Xử lý PWM từ tay trái
        if left_speed is not None:
            # Luôn hiển thị tốc độ tay trái
            set_speed_value(left_speed)
            
            # Tìm chân đang BẬT để điều khiển
            active_channels = [i+1 for i in range(5) if channel_states[i]]
            
            if len(active_channels) > 0:
                # Ưu tiên chân cuối cùng được bật
                target = active_channels[-1]
                left_hand_target = target
                
                now = time.time()
                # Kiểm tra tốc độ ổn định
                if abs(left_speed - stable_speed) <= 5:
                    if stable_speed_start == 0:
                        stable_speed_start = now
                    
                    held_time = now - stable_speed_start
                    if held_time >= speed_hold_threshold:
                        last_sent = last_speed_sent.get(target, -1)
                        # Gửi tốc độ left_speed thực tế (KHÔNG PHẢI 100!)
                        if abs(left_speed - last_sent) >= 3:
                            if update_channel_speed(target, left_speed):
                                last_speed_sent[target] = left_speed
                                set_status_text(f"⚡ Chân {target}: {left_speed}%")
                                update_channel_ui()
                        stable_speed_start = now
                else:
                    stable_speed = left_speed
                    stable_speed_start = now
            else:
                # Không có chân nào BẬT
                left_hand_target = 0
        else:
            # Không có tay trái → Các chân BẬT chạy ở PWM hiện tại
            set_speed_value(0)
            left_hand_target = 0

        # Hiển thị frame
        img = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        img = img.resize((480, 360))
        imgtk = ImageTk.PhotoImage(image=img)
        camera_label.imgtk = imgtk
        camera_label.configure(image=imgtk)

    cap.release()

# ===================== VOICE CONTROL LOOP =====================
def voice_control_loop(set_voice_status, update_channel_ui):
    global running, channel_states, channel_speeds, openai_client
    state = "waiting_for_hello"
    last_command_time = time.time()
    gpt_mode = False
    
    while running:
        try:
            if state == "waiting_for_hello":
                set_voice_status("🎤 Chờ 'Hello boss'...")
                text = recognize_from_mic(timeout=5)
                
                if "hello boss" in text:
                    state = "listening_for_command"
                    speak("Xin chào, tôi đã sẵn sàng")
                    set_voice_status("🎤 Sẵn sàng nhận lệnh")
                    last_command_time = time.time()
            
            elif state == "listening_for_command":
                text = recognize_from_mic(timeout=5)
                
                if text:
                    print(f"Lệnh: {text}")
                    last_command_time = time.time()
                    
                    # ===== CHẾ ĐỘ THÔNG MINH (ChatGPT) =====
                    if "chế độ thông minh" in text:
                        if openai_client is None:
                            speak("Chức năng ChatGPT chưa được cấu hình. Vui lòng thêm API key trong cài đặt.")
                            set_voice_status("❌ ChatGPT chưa cấu hình")
                            continue
                        
                        gpt_mode = True
                        speak("Đã bật chế độ thông minh. Bạn có thể hỏi bất cứ điều gì. Nói 'thoát' để quay lại.")
                        set_voice_status("🧠 Chế độ thông minh")
                        
                        while gpt_mode and running:
                            while is_speaking:
                                time.sleep(0.05)
                            
                            try:
                                user_input = recognize_from_mic(timeout=8)
                                print(f"YOU (GPT): {user_input}")
                                
                                # Thoát chế độ GPT
                                if any(x in user_input for x in ["thoát", "kết thúc", "dừng", "quay lại"]):
                                    speak("Đã thoát chế độ thông minh")
                                    set_voice_status("🎤 Sẵn sàng nhận lệnh")
                                    gpt_mode = False
                                    break
                                
                                # Gọi ChatGPT
                                try:
                                    response = openai_client.chat.completions.create(
                                        model="gpt-4o-mini",
                                        messages=[
                                            {"role": "system", "content": "Bạn là trợ lý thông minh, trả lời ngắn gọn bằng tiếng Việt."},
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
                                speak("Tôi không nghe rõ, bạn nói lại.")
                        
                        continue
                    
                    # Toggle chân (bật/tắt)
                    for i in range(1, 6):
                        if f"bật chân {i}" in text or f"mở chân {i}" in text:
                            if not channel_states[i-1]:
                                ok, new_state = toggle_channel(i)
                                if ok:
                                    speak(f"Đã bật chân {i}")
                                    set_voice_status(f"✅ Chân {i}: BẬT")
                                    update_channel_ui()
                            break
                        
                        elif f"tắt chân {i}" in text:
                            if channel_states[i-1]:
                                ok, new_state = toggle_channel(i)
                                if ok:
                                    speak(f"Đã tắt chân {i}")
                                    set_voice_status(f"⭕ Chân {i}: TẮT")
                                    update_channel_ui()
                            break
                    
                    # Điều khiển PWM bằng giọng nói
                    import re
                    
                    match = re.search(r'tốc độ chân (\d) (?:là|lên) (\d+)', text)
                    if not match:
                        match = re.search(r'đặt chân (\d) ở (\d+)', text)
                    if not match:
                        match = re.search(r'chân (\d) tốc độ (\d+)', text)
                    
                    if match:
                        ch = int(match.group(1))
                        speed = int(match.group(2))
                        speed = max(0, min(100, speed))
                        
                        if 1 <= ch <= 5:
                            if not channel_states[ch-1]:
                                toggle_channel(ch)
                            
                            if update_channel_speed(ch, speed):
                                speak(f"Chân {ch} tốc độ {speed} phần trăm")
                                set_voice_status(f"⚡ Chân {ch}: {speed}%")
                                update_channel_ui()
                    
                    # Tắt tất cả
                    if "tắt tất cả" in text or "tắt hết" in text:
                        if send_all_stop():
                            for i in range(5):
                                channel_states[i] = False
                                channel_speeds[i] = 0
                            speak("Đã tắt tất cả")
                            set_voice_status("⭕ Tất cả TẮT")
                            update_channel_ui()
                    
                    # Dừng voice control
                    elif "dừng" in text or "tạm biệt" in text:
                        speak("Tạm biệt")
                        state = "waiting_for_hello"
                        set_voice_status("💤 Đã dừng")
                
                # Timeout sau 30s
                if time.time() - last_command_time > 30:
                    speak("Tôi sẽ nghỉ ngơi")
                    state = "waiting_for_hello"
                    set_voice_status("💤 Timeout")
        
        except Exception as e:
            print(f"Lỗi voice: {e}")
            time.sleep(0.5)

# ===================== TKINTER UI =====================
def open_settings(root, refresh_title):
    global openai_client
    win = tk.Toplevel(root)
    win.title("⚙️ Cài đặt")
    win.geometry("380x460")
    win.resizable(False, False)
    win.grab_set()

    tk.Label(win, text="ESP32 IP:", anchor="w").pack(fill="x", padx=12, pady=(12, 0))
    ip_local = tk.StringVar(value=cfg.get("esp32_ip", ""))
    tk.Entry(win, textvariable=ip_local).pack(fill="x", padx=12)

    tk.Label(win, text="ESP32 API Key:", anchor="w").pack(fill="x", padx=12, pady=(10, 0))
    key_local = tk.StringVar(value=cfg.get("esp32_key", ""))
    tk.Entry(win, textvariable=key_local).pack(fill="x", padx=12)

    tk.Label(win, text="OpenAI API Key:", anchor="w").pack(fill="x", padx=12, pady=(10, 0))
    openai_key_local = tk.StringVar(value=cfg.get("openai_api_key", ""))
    tk.Entry(win, textvariable=openai_key_local, show="*").pack(fill="x", padx=12)

    tk.Label(win, text="Hold Time (s):", anchor="w").pack(fill="x", padx=12, pady=(10, 0))
    hold_local = tk.StringVar(value=str(cfg.get("hold_time", 3.0)))
    tk.Entry(win, textvariable=hold_local).pack(fill="x", padx=12)

    tk.Label(win, text="Stable Frames:", anchor="w").pack(fill="x", padx=12, pady=(10, 0))
    frames_local = tk.StringVar(value=str(cfg.get("stable_frames", 12)))
    tk.Entry(win, textvariable=frames_local).pack(fill="x", padx=12)

    tk.Label(win, text="Cooldown (s):", anchor="w").pack(fill="x", padx=12, pady=(10, 0))
    cooldown_local = tk.StringVar(value=str(cfg.get("cooldown", 1.0)))
    tk.Entry(win, textvariable=cooldown_local).pack(fill="x", padx=12)

    def save_and_close():
        global openai_client
        try:
            cfg["esp32_ip"] = ip_local.get().strip()
            cfg["esp32_key"] = key_local.get().strip()
            cfg["openai_api_key"] = openai_key_local.get().strip()
            cfg["hold_time"] = float(hold_local.get())
            cfg["stable_frames"] = int(frames_local.get())
            cfg["cooldown"] = float(cooldown_local.get())
            save_config(cfg)
            
            # Cập nhật OpenAI client
            if OPENAI_AVAILABLE and cfg["openai_api_key"].startswith("sk-"):
                try:
                    openai_client = OpenAI(api_key=cfg["openai_api_key"])
                    print("✅ OpenAI client đã cập nhật")
                except:
                    openai_client = None
            
            refresh_title()
            messagebox.showinfo("OK", "Đã lưu cấu hình.")
            win.destroy()
        except Exception:
            messagebox.showerror("Lỗi", "Cấu hình không hợp lệ.")

    tk.Button(win, text="Lưu", width=12, command=save_and_close).pack(pady=12)

def build_ui():
    global current_action_text, right_count_var, speed_var, voice_status_var, hold_progress_var

    root = tk.Tk()
    root.title("Hand Gesture PWM Control")

    def refresh_title():
        root.title(f"Hand PWM Toggle | IP: {cfg['esp32_ip']}")

    refresh_title()
    root.geometry("540x960")

    tk.Label(root, text="🎮 HAND GESTURE PWM CONTROL", 
             font=("Arial", 16, "bold")).pack(pady=10)
    
    tk.Label(root, text="(Giữ 3s để xác nhận)", 
             font=("Arial", 9), fg="gray").pack()

    camera_label = tk.Label(root)
    camera_label.pack()

    # Progress bar (giữ 3s)
    hold_progress_var = tk.DoubleVar(value=0.0)
    progress_frame = tk.Frame(root)
    progress_frame.pack(pady=4)
    tk.Label(progress_frame, text="Giữ:", font=("Arial", 9)).pack(side="left", padx=4)
    progress_bar = ttk.Progressbar(progress_frame, variable=hold_progress_var, 
                                   maximum=1.0, length=200, mode='determinate')
    progress_bar.pack(side="left")

    current_action_text = tk.StringVar(value="Sẵn sàng.")
    tk.Label(root, textvariable=current_action_text, 
             font=("Arial", 11), fg="blue").pack(pady=4)

    voice_status_var = tk.StringVar(value="🎤 Voice: Chờ...")
    tk.Label(root, textvariable=voice_status_var, 
             font=("Arial", 11), fg="green").pack(pady=4)

    row = tk.Frame(root)
    row.pack(pady=6)

    right_count_var = tk.IntVar(value=0)
    speed_var = tk.IntVar(value=0)

    tk.Label(row, text="Tay phải:", font=("Arial", 11)).grid(row=0, column=0, padx=6)
    tk.Label(row, textvariable=right_count_var, font=("Arial", 16), fg="green").grid(row=0, column=1)

    speed_frame = tk.Frame(root)
    speed_frame.pack(pady=6)
    tk.Label(speed_frame, text="Tay trái:", font=("Arial", 11)).pack(side="left", padx=4)
    tk.Label(speed_frame, textvariable=speed_var, font=("Arial", 18, "bold"), fg="purple").pack(side="left")
    tk.Label(speed_frame, text="%", font=("Arial", 10)).pack(side="left")

    channel_frame = ttk.LabelFrame(root, text="Channel States")
    channel_frame.pack(fill="x", padx=12, pady=8)

    channel_labels = []
    for i in range(5):
        frame = tk.Frame(channel_frame)
        frame.grid(row=i//2, column=i%2, padx=8, pady=4, sticky="w")
        
        lbl = tk.Label(frame, text=f"Chân {i+1}: OFF", width=12, anchor="w")
        lbl.pack(side="left")
        channel_labels.append(lbl)

    def update_channel_ui():
        for i in range(5):
            is_on = channel_states[i]
            speed = channel_speeds[i]
            
            if is_on:
                channel_labels[i].config(
                    text=f"Chân {i+1}: {speed}% ●", 
                    fg="green", 
                    font=("Arial", 10, "bold")
                )
            else:
                channel_labels[i].config(
                    text=f"Chân {i+1}: OFF", 
                    fg="gray", 
                    font=("Arial", 10)
                )

    update_channel_ui()

    def all_stop():
        global channel_states, channel_speeds
        if send_all_stop():
            for i in range(5):
                channel_states[i] = False
                channel_speeds[i] = 0
            update_channel_ui()
            current_action_text.set("Đã tắt tất cả")

    tk.Button(root, text="ALL STOP", bg="red", fg="white", 
              width=24, height=2, command=all_stop).pack(pady=8)

    tk.Button(root, text="⚙️ Cài đặt", width=28,
              command=lambda: open_settings(root, refresh_title)).pack(pady=6)

    def set_status_text(txt):
        current_action_text.set(txt)

    def set_right_count(v):
        right_count_var.set(int(v))

    def set_speed_value(v):
        speed_var.set(int(v))

    def set_voice_status(txt):
        voice_status_var.set(txt)

    def set_hold_progress(p):
        hold_progress_var.set(p)

    hand_thread = threading.Thread(
        target=hand_tracking_loop,
        args=(camera_label, set_status_text, set_right_count, set_speed_value, 
              update_channel_ui, set_hold_progress),
        daemon=True
    )
    hand_thread.start()

    voice_thread = threading.Thread(
        target=voice_control_loop,
        args=(set_voice_status, update_channel_ui),
        daemon=True
    )
    voice_thread.start()

    def on_close():
        global running
        running = False
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    root.mainloop()

if __name__ == "__main__":
    build_ui()