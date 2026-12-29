"""KI-Scan V4.7.3 Fortschrittsanzeige (F26) und Messung der KI-Aufrufe (F27).

- Lesbare Statuszeilen in Konsole und Tagesprotokoll: Phase, Dokument i/n, fertige
  Dokumente, Modell, Verarbeitungsschritt, Laufzeit seit Start.
- Lebenszeichen alle 60 s waehrend einer laufenden KI-Anfrage.
- Statusdatei Programm/status_v473.json (fuer das Pruefenster aus Paket 2).
- Je KI-Aufruf: tatsaechlich neu verarbeitete Prompt-Token, Zeiten, Token/s.
- Feste Thread-Zahl (cpu_threads) fuer die CPU-Verarbeitung.
Keine Dokumentinhalte in Meldungen, Statusdatei oder Messwerten.
Die KI-Anfrage selbst (Prompt, Schema, Optionen ausser num_thread) ist identisch mit V4.6/V4.7.2.
"""
import datetime as dt
import json
import os
import threading
import time
import uuid
from pathlib import Path
import jsonschema
from ki_scan_quality_v46_r24 import LocalModel, Review, BASE, SMALL, LARGE

MODEL_DE = {SMALL: '9b', LARGE: '27b'}
PHASES = [('identity_extract', 'Identitaetserkennung'), ('identity_check', 'Gegenpruefung Identitaet'),
          ('identity_attempt', 'Identitaetspruefung'), ('identity_self_correction', 'Selbstkorrektur Dokumentart'),
          ('visual_ocr_retry', 'zweite OCR (Tesseract)'), ('names_type', 'Abgleich Dokumentart'), ('names_sender', 'Abgleich Absender'),
          ('type_change', 'Gegenpruefung Dokumentart'), ('date', 'Datumsermittlung'), ('category', 'Kategorisierung')]


def fmt(seconds):
    s = int(seconds)
    return f'{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}'


def phase_de(name):
    for key, label in PHASES:
        if name and name.startswith(key):
            return label
    return name or ''


class Reporter:
    def __init__(self, log, status_file=None, heartbeat=60):
        self.log, self.status_file, self.heartbeat = log, status_file, heartbeat
        self.t0 = time.monotonic()
        self.stage, self.total, self.pos, self.done, self.doc = '', 0, 0, 0, ''
        self.model, self.step = '', ''
        self.lock = threading.Lock()

    def line(self, text):
        self.log.info('[%s] %s', fmt(time.monotonic() - self.t0), text)
        self.write_status()

    def write_status(self):
        if self.status_file is None:
            return
        data = {'zeit': dt.datetime.now().astimezone().isoformat(timespec='seconds'), 'laufzeit_s': round(time.monotonic() - self.t0),
                'phase': self.stage, 'dokument': self.pos, 'gesamt': self.total, 'fertig': self.done, 'modell': self.model,
                'schritt': self.step, 'datei': self.doc}
        temp = Path(self.status_file).with_name('.status-' + uuid.uuid4().hex + '.tmp')
        try:
            temp.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
            os.replace(temp, self.status_file)
        except OSError:
            pass
        finally:
            temp.unlink(missing_ok=True)

    def head(self):
        return f'{self.stage} · Dokument {self.pos}/{self.total} · {self.done} fertig'

    def start_stage(self, label, total, note=''):
        self.stage, self.total, self.pos = label, total, 0
        self.line(f'{label}: {total} Dokument(e){" " + note if note else ""}')

    def start_doc(self, pos, name):
        self.pos, self.doc, self.step = pos, name, ''
        self.line(f'{self.head()} · {name}')

    def event(self, **kw):
        if kw.get('model'):
            self.model = MODEL_DE.get(kw['model'], kw['model'])
        step = phase_de(kw.get('phase', ''))
        if kw.get('window') and kw.get('total'):
            step += f" (Abschnitt {kw['window']}/{kw['total']})"
        if kw.get('pages') and kw.get('phase') == 'identity_attempt':
            step += f" (Seiten 1-{kw['pages']}{', fokussiert' if kw.get('focused') else ''})"
        self.step = step
        self.line(f'{self.head()} · {self.model} · {step}')

    def finish_doc(self):
        self.done += 1

    def waiting(self, seconds, model):
        self.line(f'  ... wartet auf KI-Antwort seit {int(seconds // 60)}:{int(seconds % 60):02d} min ({MODEL_DE.get(model, model)}, {self.step or "Analyse"})')

    def summary(self, text):
        self.line(text)


class MeteredModel(LocalModel):
    """Wie LocalModel (V4.6), zusaetzlich: Messung, Lebenszeichen, feste Thread-Zahl. Bleibt fuer den Stapel geladen."""

    def __init__(self, threads=None, reporter=None, on_call=None):
        super().__init__()
        self.threads, self.reporter, self.on_call = threads, reporter, on_call
        self.stats = []

    def _beat(self, stop, model, started):
        while not stop.wait(self.reporter.heartbeat if self.reporter else 60):
            if self.reporter:
                self.reporter.waiting(time.monotonic() - started, model)

    def __call__(self, model, system, payload, schema):
        if self.active != model:
            self.switch(model)
        if len(payload) > 12500:
            raise Review('Evidence synthesis budget exceeded')
        options = dict(temperature=0, num_ctx=8192, num_predict=900)
        if self.threads:
            options['num_thread'] = int(self.threads)
        started = time.monotonic()
        stop = threading.Event()
        beat = threading.Thread(target=self._beat, args=(stop, model, started), daemon=True)
        beat.start()
        try:
            r = self.api('/api/generate', dict(model=model, system=BASE + system, prompt=payload, format=schema, stream=False,
                                               think=False, keep_alive='10m', options=options))
        finally:
            stop.set()
        rec = {'modell': MODEL_DE.get(model, model), 'eingabe_zeichen': len(BASE) + len(system) + len(payload),
               'prompt_token_neu': int(r.get('prompt_eval_count') or 0), 'prompt_s': round((r.get('prompt_eval_duration') or 0) / 1e9, 1),
               'antwort_token': int(r.get('eval_count') or 0), 'antwort_s': round((r.get('eval_duration') or 0) / 1e9, 1),
               'laden_s': round((r.get('load_duration') or 0) / 1e9, 1), 'gesamt_s': round(time.monotonic() - started, 1)}
        self.stats.append(rec)
        if self.on_call:
            self.on_call(rec)
        if r.get('done_reason') != 'stop':
            raise Review('Model response incomplete')
        a = json.loads(r['response'])
        jsonschema.validate(a, schema)
        return a

    def close(self):
        pass

    def finish(self):
        LocalModel.close(self)

    def take_stats(self):
        stats, self.stats = self.stats, []
        return stats


def stats_summary(stats):
    """F27: Kennzahlen der KI-Aufrufe. 'Neu verarbeitet' < ca. 100 % der geschaetzten Eingabe deutet auf Cache-Nutzung."""
    if not stats:
        return {}
    out = {}
    for model in sorted({s['modell'] for s in stats}):
        part = [s for s in stats if s['modell'] == model]
        tokens = sum(s['prompt_token_neu'] for s in part)
        secs = sum(s['prompt_s'] for s in part)
        est = sum(s['eingabe_zeichen'] for s in part) / 3.5
        out[model] = {'aufrufe': len(part), 'prompt_token_neu': tokens, 'prompt_s': round(secs, 1),
                      'prompt_token_pro_s': round(tokens / secs, 1) if secs else 0,
                      'neu_verarbeitet_ca_prozent_der_eingabe': round(100 * tokens / est) if est else 0,
                      'antwort_s': round(sum(s['antwort_s'] for s in part), 1), 'laden_s': round(sum(s['laden_s'] for s in part), 1),
                      'gesamt_s': round(sum(s['gesamt_s'] for s in part), 1)}
    return out


def auto_threads(setting):
    if setting in (None, 'auto'):
        return max(1, (os.cpu_count() or 2) // 2)  # physische Kerne (Hyperthreading bringt bei LLM-CPU-Last meist nichts)
    return int(setting)
