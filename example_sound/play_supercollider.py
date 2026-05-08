"""
Play Twinkle Twinkle Little Star using SuperCollider via Supriya
"""

import time
import subprocess
import supriya
from supriya import Envelope, synthdef
from supriya.ugens import EnvGen, Out, SinOsc

from example_sound.melody_data import TWINKLE_MELODY


@synthdef()
def simple_sine(frequency=440, amplitude=0.1, gate=1):
    sine = SinOsc.ar(frequency=frequency) * amplitude
    envelope = EnvGen.kr(envelope=Envelope.adsr(), gate=gate, done_action=2)
    Out.ar(bus=0, source=[sine * envelope] * 2)


def play_twinkle_star():
    """Play Twinkle Twinkle Little Star"""
    # Check if JACK is already running, if not start it
    print("Checking JACK server...")
    import os
    jack_running = os.system("pgrep -x jackd > /dev/null 2>&1") == 0

    if not jack_running:
        print("Starting JACK server...")
        jack_proc = subprocess.Popen(
            ["jackd", "-d", "alsa", "-d", "hw:1,0", "-r", "48000"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL
        )
        time.sleep(3)
    else:
        print("JACK already running")
        jack_proc = None

    # Boot server
    print("Booting SuperCollider server...")
    server = supriya.Server().boot()

    # Add synthdef
    _ = server.add_synthdefs(simple_sine)
    _ = server.sync()

    print("Playing Twinkle Twinkle Little Star (SuperCollider)")
    print("=" * 50)

    # Play melody
    for step in TWINKLE_MELODY.steps:
        note_num = step.degree
        duration = step.duration
        freq = TWINKLE_MELODY.notes.freq(note_num)
        print(f"  Note: {note_num} ({freq:.2f} Hz), Duration: {duration:.2f}s")

        synth = server.add_synth(simple_sine, frequency=freq, amplitude=0.15)
        time.sleep(duration)
        synth.free()

    print("=" * 50)
    print("Done!")

    # Quit server
    server.quit()
    if jack_proc:
        jack_proc.terminate()
        jack_proc.wait()


if __name__ == "__main__":
    play_twinkle_star()
