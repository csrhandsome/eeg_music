"""
DDSP Quick Start Guide
======================

This script demonstrates how to use the new DDSP audio synthesis system.
"""

import numpy as np
from eeg_music.audio import create_ddsp_player

# ============================================================================
# 1. Basic Usage - Play a single note
# ============================================================================

print("1. Creating DDSP player...")
player = create_ddsp_player(sample_rate=44100)  # 使用标准采样率

print("2. Playing a note with balanced timbre...")
action = np.array(
    [
        0.25,  # a0: 25% Violin
        0.25,  # a1: 25% Saxophone
        0.25,  # a2: 25% Flute
        0.25,  # a3: 25% Trumpet
        0.5,  # a4: Medium articulation
        0.2,  # a5: Light vibrato
    ]
)
player.play_ddsp_note(freq=440, action=action, duration=1.0)

# ============================================================================
# 2. Timbre Exploration - Different instrument blends
# ============================================================================

print("\n3. Exploring different timbres...")

# Pure Violin
print("   - Pure Violin")
action_violin = np.array([1.0, 0.0, 0.0, 0.0, 0.7, 0.3])
player.play_ddsp_note(freq=440, action=action_violin, duration=1.0)

# Pure Saxophone
print("   - Pure Saxophone")
action_sax = np.array([0.0, 1.0, 0.0, 0.0, 0.7, 0.3])
player.play_ddsp_note(freq=440, action=action_sax, duration=1.0)

# Hybrid: 70% Violin + 30% Flute
print("   - Hybrid: Violin + Flute")
action_hybrid = np.array([0.7, 0.0, 0.3, 0.0, 0.7, 0.3])
player.play_ddsp_note(freq=440, action=action_hybrid, duration=1.0)

# ============================================================================
# 3. Articulation Control
# ============================================================================

print("\n4. Articulation variations...")

# Plucked (like guitar)
print("   - Plucked articulation")
action_pluck = np.array([0.25, 0.25, 0.25, 0.25, 0.0, 0.1])
player.play_ddsp_note(freq=440, action=action_pluck, duration=1.0)

# Bowed (like violin)
print("   - Bowed articulation")
action_bow = np.array([0.25, 0.25, 0.25, 0.25, 1.0, 0.1])
player.play_ddsp_note(freq=440, action=action_bow, duration=1.0)

# ============================================================================
# 4. Vibrato Control
# ============================================================================

print("\n5. Vibrato variations...")

# No vibrato
print("   - No vibrato")
action_no_vib = np.array([0.25, 0.25, 0.25, 0.25, 0.5, 0.0])
player.play_ddsp_note(freq=440, action=action_no_vib, duration=1.5)

# Heavy vibrato
print("   - Heavy vibrato")
action_heavy_vib = np.array([0.25, 0.25, 0.25, 0.25, 0.5, 1.0])
player.play_ddsp_note(freq=440, action=action_heavy_vib, duration=1.5)

# ============================================================================
# 6. Playing a melody
# ============================================================================

print("\n6. Playing a simple melody...")

melody = [
    (261.63, 0.5),  # C4
    (293.66, 0.5),  # D4
    (329.63, 0.5),  # E4
    (349.23, 0.5),  # F4
    (392.00, 0.5),  # G4
    (440.00, 0.5),  # A4
    (493.88, 0.5),  # B4
    (523.25, 1.0),  # C5
]

action_melody = np.array([0.3, 0.3, 0.2, 0.2, 0.6, 0.4])

for freq, duration in melody:
    player.play_ddsp_note(freq=freq, action=action_melody, duration=duration)

print("\nDone! DDSP system is working correctly.")

# ============================================================================
# 7. Using with NodePlayer
# ============================================================================

print("\n7. Alternative: Using NodePlayer...")
from eeg_music.audio.NodePlayer import NodePlayer

node_player = NodePlayer()
node_player.play_ddsp_note(
    freq=440, action=np.array([0.25, 0.25, 0.25, 0.25, 0.5, 0.3]), duration=1.0
)

print("\nAll examples completed!")
