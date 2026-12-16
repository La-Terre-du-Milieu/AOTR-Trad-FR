"""Sous-titres complets des cinématiques laissées en VO (décision du 16/12/2026 : campagne « Le Seigneur des Anneaux »
en VO, trop de dissonance entre cinématiques VF et dialogues de mission VO ; sous-titres français partout).

build_submod.py livre en VO toute cinématique présente dans soustitres.csv : il suffit d'y mettre ses sous-titres.
Pour chaque extrait (data/audio/speech/<fichier>.mp3) :
  - découpage et minutage : Whisper anglais (medium.en) sur la VO, répliques coupées à 60 caractères ;
  - « FR doublage » : Whisper français (medium) sur notre VF calée (work/cinematiques/vf/<fichier>.mp3, même minutage) ;
  - « sous-titres FR » : sous-titres français du film au même moment (colonne « morceaux » de liste.csv : début de
    l'extrait -> seconde du film) ;
  - « passage » : film, ou AotR (voix propre au mod, à traduire depuis la VO).
Les répliques déjà sous-titrées dans soustitres.csv (passages AotR) sont gardées.

À lancer avec le Python du projet Shire (faster-whisper + CUDA) :
  ..\\Shire\\.venv\\Scripts\\python.exe tools\\soustitres_vo.py prepare ["AOTRCampaign*"]
      -> work/cinematiques/vo_soustitres/a_relire.csv (clé ; vidéo ; fichier ; début ; fin ; passage ; VO ;
         FR doublage ; sous-titres FR)
  python tools\\soustitres_vo.py integre <relu.csv>          (colonnes clé ; FR) -> lignes ajoutées à soustitres.csv
"""
import csv
import fnmatch
import json
import os
import re
import sys

import cinematiques_vf as cv
import films_texte
import soustitres

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LISTE = os.path.join(ROOT, 'work', 'cinematiques', 'vf', 'liste.csv')
VF_DIR = os.path.join(ROOT, 'work', 'cinematiques', 'vf')
OUT = os.path.join(ROOT, 'work', 'cinematiques', 'vo_soustitres')
CACHE = os.path.join(OUT, 'cache')
TABLE = os.path.join(ROOT, 'soustitres.csv')
COLS = ['clé', 'vidéo', 'fichier', 'début', 'fin', 'passage', 'VO', 'FR doublage', 'sous-titres FR']


def model(name):
    from faster_whisper import WhisperModel
    try:
        return WhisperModel(name, device='cuda', compute_type='int8_float16')
    except Exception:
        return WhisperModel(name, device='cpu', compute_type='int8')


def words(m, path, lang, key):
    """[(début, fin, mot)] avec cache."""
    os.makedirs(CACHE, exist_ok=True)
    cache = os.path.join(CACHE, f'{key}_{lang}.json')
    if os.path.exists(cache):
        return json.load(open(cache, encoding='utf-8'))
    opts = dict(language=lang, beam_size=5, word_timestamps=True, condition_on_previous_text=False)
    if lang == 'en':
        opts['vad_filter'] = True
    else:
        opts['initial_prompt'] = films_texte.PROMPT
    segs, _ = m.transcribe(path, **opts)
    out = [[[w.start, w.end, w.word] for w in (s.words or [])] for s in segs]
    json.dump(out, open(cache, 'w', encoding='utf-8'), ensure_ascii=False)
    return out


def film_pieces(row):
    """[(début, fin, chemin du film, seconde du film au début)] d'après la colonne morceaux."""
    out = []
    for m in row['morceaux'].split(' | '):
        g = re.match(r'([\d.]+)-([\d.]+) (.+?) ([\d.]+)s', m)
        if g and not g[3].startswith('EA '):
            path = os.path.join(cv.FILMS_DIR, g[3] + '.mkv')
            if os.path.exists(path):
                out.append((float(g[1]), float(g[2]), path, float(g[4])))
    return out


def prepare(pattern='AOTRCampaign*'):
    rows = [r for r in soustitres.read_csv(LISTE) if fnmatch.fnmatch(r['fichier'], pattern) and r['vidéo']]
    have = soustitres.read_csv(TABLE)
    en_model, fr_model, subs_cache, out = None, None, {}, []
    for r in rows:
        f = r['fichier']
        vo_clip = os.path.join(soustitres.SPEECH, f + '.mp3')
        vf_clip = os.path.join(VF_DIR, f + '.mp3')
        if en_model is None:
            en_model, fr_model = model('medium.en'), model('medium')
        en = words(en_model, vo_clip, 'en', f)
        fr = sum(words(fr_model, vf_clip, 'fr', f), []) if os.path.exists(vf_clip) else []
        done = [(float(x['début']), float(x['fin'])) for x in have if x['fichier'] == f]
        n = max([int(m[1]) for x in have if x['fichier'] == f for m in [re.search(r'_(\d+)\w*$', x['clé'])] if m]
                + [0])
        pieces = film_pieces(r)
        added = 0
        for seg in en:
            seg = [cv_word(w) for w in seg]
            for part in soustitres.chunks(seg):
                a, b = part[0].start, part[-1].end
                mid = (a + b) / 2
                if any(lo - 0.3 <= mid <= hi + 0.3 for lo, hi in done):
                    continue
                n += 1
                added += 1
                said = ''.join(w for s, e, w in fr if a - 0.15 <= (s + e) / 2 <= b + 0.5)
                piece = next((p for p in pieces if p[0] - 0.2 <= mid <= p[1] + 0.2), None)
                sub = ''
                if piece:
                    lo, hi, path, t0 = piece
                    if path not in subs_cache:
                        subs_cache[path] = films_texte.subtitles(path)
                    fa = t0 + (a - lo)
                    sub = films_texte.subs_between(subs_cache[path], fa, b - a)
                out.append({'clé': f'AOTRFR_{f.replace(" ", "")}_{n:02d}', 'vidéo': r['vidéo'], 'fichier': f,
                            'début': f'{a:.2f}', 'fin': f'{b:.2f}', 'passage': 'film' if piece else 'AotR',
                            'VO': ''.join(w.word for w in part).strip(),
                            'FR doublage': re.sub(r'\s+', ' ', said).strip(), 'sous-titres FR': sub})
        print(f'{f:24} {added:3} sous-titres', flush=True)
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, 'a_relire.csv'), 'w', encoding='utf-8-sig', newline='') as fh:
        w = csv.DictWriter(fh, fieldnames=COLS, delimiter=';')
        w.writeheader()
        w.writerows(out)
    print(f'{len(out)} sous-titres à relire -> {os.path.join(OUT, "a_relire.csv")}')


class _W:
    __slots__ = ('start', 'end', 'word')

    def __init__(self, s, e, w):
        self.start, self.end, self.word = s, e, w


def cv_word(w):
    return _W(*w)


def integre(reviewed):
    fr = {r['clé']: r['FR'].strip() for r in soustitres.read_csv(reviewed) if r.get('FR', '').strip()}
    todo = soustitres.read_csv(os.path.join(OUT, 'a_relire.csv'))
    table = soustitres.read_csv(TABLE)
    keys = {r['clé'] for r in table}
    n = 0
    for r in todo:
        if r['clé'] in fr and r['clé'] not in keys:
            table.append({c: r[c] for c in ('clé', 'vidéo', 'fichier', 'début', 'fin', 'VO')} | {'FR': fr[r['clé']]})
            n += 1
    table.sort(key=lambda r: (r['fichier'], float(r['début'])))
    soustitres.write_csv(TABLE, table)
    print(f'{n} sous-titres ajoutés à {TABLE} ; {len(todo) - n} sans FR (non sous-titrés)')


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == 'integre':
        integre(sys.argv[2])
    elif len(sys.argv) > 1 and sys.argv[1] == 'prepare':
        prepare(*sys.argv[2:3])
    else:
        sys.exit(__doc__)
