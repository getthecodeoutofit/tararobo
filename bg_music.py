# """
# bg_music.py
# -----------
# Plays background music on its own pygame mixer channel, used only
# during the greeting.
# """

# import os
# import pygame

# BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# BG_MUSIC_FILE = os.path.join(BASE_DIR, "background.mp3")

# BG_VOLUME = 0.25

# _bg_channel = None
# _bg_sound = None


# def init_bg_music():
#     """Call this ONCE, right after pygame.mixer.init()."""
#     global _bg_sound, _bg_channel

#     if not os.path.exists(BG_MUSIC_FILE):
#         print(f"[bgmusic] No file found at {BG_MUSIC_FILE} - background music disabled.")
#         return

#     try:
#         _bg_sound = pygame.mixer.Sound(BG_MUSIC_FILE)
#         _bg_channel = pygame.mixer.Channel(7)  # reserve channel 7 just for music
#         print("[bgmusic] Background music loaded.")
#     except Exception as e:
#         print(f"[bgmusic] Failed to load background music: {e}")
#         _bg_sound = None
#         _bg_channel = None


# def start_bg_music():
#     if _bg_sound is None or _bg_channel is None:
#         return
#     _bg_channel.set_volume(BG_VOLUME)
#     _bg_channel.play(_bg_sound, loops=-1)   # loop while greeting plays


# def stop_bg_music():
#     if _bg_channel is not None:
#         _bg_channel.stop()