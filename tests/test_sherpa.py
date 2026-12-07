"""NEO: standalone streaming microphone test (no cloud/API calls)."""
import argparse
from collections import deque
from pathlib import Path
from queue import Queue, Empty, Full
from threading import Event
from time import perf_counter

import numpy as np
import sounddevice as sd
import sherpa_onnx
import torch
from silero_vad import load_silero_vad

RATE = 16000
BLOCK = 512
MODEL = 'sherpa-onnx-nemotron-3.5-asr-streaming-0.6b-560ms-int8-2026-06-11'


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--model', type=Path, default=Path(__file__).resolve().parent / 'models' / MODEL)
    p.add_argument('--threads', type=int, default=4)
    p.add_argument('--silence', type=float, default=0.35)
    p.add_argument('--device', type=int, default=None)
    args = p.parse_args()
    paths = {k: str(args.model / v) for k, v in {
        'tokens': 'tokens.txt', 'encoder': 'encoder.int8.onnx',
        'decoder': 'decoder.int8.onnx', 'joiner': 'joiner.int8.onnx'}.items()}
    for path in paths.values():
        if not Path(path).is_file():
            p.error(f'Modello mancante: {path}')
    print('Caricamento modelli...', flush=True)
    recognizer = sherpa_onnx.OnlineRecognizer.from_transducer(
        **paths, num_threads=args.threads, sample_rate=RATE,
        feature_dim=80, provider='cpu', decoding_method='greedy_search')
    torch.set_num_threads(1)
    vad = load_silero_vad(onnx=True)
    print('Pronto. Invio per parlare, q + Invio per uscire.')
    while input('\n> ').strip().lower() != 'q':
        vad.reset_states()
        stream = recognizer.create_stream()
        stream.set_option('language', 'it')
        frames = Queue(maxsize=256)
        dropped = Event()
        pre = deque(maxlen=10)
        active = False
        last_voice = None
        speech_start = None
        last_text = ''
        samples = 0
        decode_time = 0.0

        def callback(indata, count, timing, status):
            if status:
                dropped.set()
            try:
                frames.put_nowait((indata[:, 0].copy(), perf_counter()))
            except Full:
                dropped.set()

        def feed(x):
            nonlocal samples, decode_time
            start = perf_counter()
            stream.accept_waveform(RATE, x)
            while recognizer.is_ready(stream):
                recognizer.decode_stream(stream)
            decode_time += perf_counter() - start
            samples += len(x)
            return recognizer.get_result_all(stream).text.strip()

        print('Parla ora...', flush=True)
        started = perf_counter()
        end_reason = 'silenzio'
        try:
            with sd.InputStream(samplerate=RATE, channels=1, dtype='float32',
                                blocksize=BLOCK, device=args.device, callback=callback):
                while True:
                    try:
                        x, captured = frames.get(timeout=1)
                    except Empty:
                        if perf_counter() - started > 12:
                            end_reason = 'timeout microfono'
                            break
                        continue
                    prob = vad(torch.from_numpy(x), RATE).item()
                    voiced = prob >= (0.35 if active else 0.5)
                    if not active:
                        pre.append(x)
                        if not voiced:
                            if captured - started > 10:
                                end_reason = 'nessun parlato'
                                break
                            continue
                        active = True
                        speech_start = captured
                        last_voice = captured
                        text = feed(np.concatenate(tuple(pre)))
                        pre.clear()
                    else:
                        if voiced:
                            last_voice = captured
                        text = feed(x)
                    if text and text != last_text:
                        print(f'Parziale: {text}', flush=True)
                        last_text = text
                    if captured - last_voice >= args.silence:
                        break
                    if captured - speech_start >= 30:
                        end_reason = 'limite 30 s'
                        break
                end_detected = perf_counter()
        except KeyboardInterrupt:
            print('\nInterrotto.')
            return
        if not active:
            print(end_reason)
            continue
        # Give the transducer enough trailing context without waiting in real time.
        audio_samples = samples
        stream.accept_waveform(RATE, np.zeros(int(RATE * 0.8), dtype=np.float32))
        stream.input_finished()
        while recognizer.is_ready(stream):
            recognizer.decode_stream(stream)
        text = recognizer.get_result_all(stream).text.strip()
        done = perf_counter()
        print(f'\nFinale: {text or "[vuoto]"}')
        print(f'Fine parlato -> testo (stima VAD): {done-last_voice:.3f} s')
        print(f'Finalizzazione dopo rilevamento: {done-end_detected:.3f} s')
        print(f'RTF streaming (solo feed/decode): {decode_time/(audio_samples/RATE):.3f}')
        if end_reason != 'silenzio':
            print(f'Fine: {end_reason}')
        if dropped.is_set():
            print('ATTENZIONE: overflow audio; misura non affidabile.')


if __name__ == '__main__':
    main()
