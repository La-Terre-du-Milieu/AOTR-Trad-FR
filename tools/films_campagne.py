"""Passe « films » sur les textes de la campagne « Le Seigneur des Anneaux » (missions « map good … »).

Pour chaque texte qu'une mission affiche, on regarde s'il reprend une réplique des films, et on relève ce qu'en dit
la VF des films pour aligner notre texte (règle : le texte du doublage, les sous-titres pour l'orthographe des noms).
Textes relevés :
  - clés lues par les cartes (SCRIPT:…, objectifs, fenêtres à portrait…), dans le map.str de la carte ou lotr.str ;
  - sous-titres ajoutés par build_submod.py (soustitres_cartes.py) : FR de work/doublage/repliques.csv.
Les répliques déjà relues le 23/11 (work/voix_vf/relecture/relu.csv, son des films) sont laissées de côté.

Calage : chaque phrase de la VO (sans le nom du locuteur) est cherchée dans les sous-titres anglais des films
(films_voix.FILMS, work/cinematiques/srt_en) ; un texte est retenu si ses phrases retrouvées couvrent au moins 60 %
de ses mots et qu'une d'elles a au moins 5 mots (une phrase courte, « What do you mean? », se trouve partout).
Puis, pour le passage du film : « FR doublage » (piste française transcrite par faster-whisper medium, comme
films_texte.py, cache commun) et « sous-titres FR » (piste française complète du même fichier).

À lancer avec le Python du projet Shire (faster-whisper + CUDA) :
  ..\\Shire\\.venv\\Scripts\\python.exe tools\\films_campagne.py [--sans-whisper]
  python tools\\films_campagne.py --applique <relu.csv>      (colonnes id ; FR ; changé)
Résultat : work/films_campagne/textes.csv (tous les textes) et films.csv (ceux qui viennent des films).
"""
import collections
import csv
import difflib
import glob
import os
import re
import shutil
import sys

import doublage
import films_voix
import mapfile
import rules
import saut_mission
import strfile

OUT = os.path.join(doublage.ROOT, 'work', 'films_campagne')
DUBBING = os.path.join(doublage.ROOT, 'work', 'doublage', 'repliques.csv')
RELU = os.path.join(doublage.ROOT, 'work', 'voix_vf', 'relecture', 'relu.csv')
MOD_MAPS = os.path.join(doublage.AOTR, 'maps')
EXTRA_MAPS = ['_rotk resources']           # bibliothèque de scènes appelée par les cartes de la campagne
COVER, LONG_SENTENCE, THRESHOLD = 0.6, 5, 0.85
SPEAKER = re.compile(r'^\s*\*?\s*([A-ZÀ-Ýa-zà-ÿ][\w\'’ .-]{0,30}?)\s*:\s+')
COLS = ['id', 'source', 'clé', 'cartes', 'VO', 'FR actuelle', 'film', 'temps (s)', 'couverture', 'VO des films',
        'FR doublage', 'sous-titres FR']


def campaign_maps():
    with open(saut_mission.INI, encoding='cp1252', errors='replace') as f:
        text = f.read()
    out = []
    for name, (a, b) in saut_mission.missions(text).items():
        m = (saut_mission.field(text[a:b], 'Map') or '').strip('"').lower()
        if m.startswith('map good') and m not in out:
            out.append(m)
    return out + EXTRA_MAPS


def map_paths(name):
    return [m for m in glob.glob(os.path.join(MOD_MAPS, name, '*.map'))
            if not doublage.OLD.search(os.path.basename(m))]


def collect():
    """[{id, source, clé, cartes, VO, FR actuelle}] : textes affichés par les missions de la campagne."""
    vo_main = strfile.read(doublage.latest_vo()).index()
    fr_main = strfile.read(os.path.join(doublage.ROOT, 'lotr.str')).index()
    done = {r['fichier'].lower() for r in doublage.read(RELU)} if os.path.exists(RELU) else set()
    lines = {r['fichier'].lower(): r for r in doublage.read(DUBBING)}
    events = doublage.audio_events()
    rows = {}
    for name in campaign_maps():
        vo_map_path = os.path.join(doublage.ROOT, 'English_folder_str', 'maps', name, 'map.str')
        fr_map_path = os.path.join(doublage.ROOT, 'maps', 'maps', name, 'map.str')
        vo_map = strfile.read(vo_map_path).index() if os.path.exists(vo_map_path) else {}
        fr_map = strfile.read(fr_map_path).index() if os.path.exists(fr_map_path) else {}
        for path in map_paths(name):
            for s in mapfile.strings(path):
                k = s.lower()
                # texte : le map.str de la carte passe devant lotr.str
                if k in vo_map:
                    rid, src, vo, fr = f'{name}|{k}', f'maps/{name}', vo_map[k], fr_map.get(k)
                elif k in vo_main:
                    rid, src, vo, fr = f'lotr.str|{k}', 'lotr.str', vo_main[k], fr_main.get(k)
                else:
                    # son joué : notre sous-titre (repliques.csv), sauf répliques des films déjà relues
                    for f in [k] + events.get(k, []):
                        r = lines.get(f)
                        if r and f not in done and r['FR'].strip():
                            row = rows.setdefault(f'repliques|{f}', {
                                'id': f'repliques|{f}', 'source': 'repliques.csv', 'clé': r['fichier'],
                                'cartes': set(), 'VO': r['VO'], 'FR actuelle': r['FR']})
                            row['cartes'].add(name)
                    continue
                row = rows.setdefault(rid, {'id': rid, 'source': src, 'clé': vo.key, 'cartes': set(),
                                            'VO': vo.text, 'FR actuelle': fr.text if fr else ''})
                row['cartes'].add(name)
    for r in rows.values():
        r['cartes'] = ', '.join(sorted(r['cartes']))
    return list(rows.values())


def strip_speaker(text):
    text = text.replace('\\n', ' ').replace('\n', ' ')
    m = SPEAKER.match(text)
    return text[m.end():] if m and len(m[1].split()) <= 4 else text


def sentences(text):
    return [s for s in re.split(r'(?<=[.!?])\s+|\s+-\s+|(?<=[.!?])(?=[A-Z])', strip_speaker(text)) if s.strip()]


def srt(key):
    """[(début, fin, texte, mots)] des sous-titres anglais d'un film (extraits par films_voix.subtitles)."""
    out = []
    path = os.path.join(films_voix.SRT, key + '.srt')
    for block in re.split(r'\n\s*\n', open(path, encoding='utf-8-sig', errors='replace').read()):
        lines = block.strip().splitlines()
        if len(lines) >= 3 and '-->' in lines[1]:
            a, b = (sum(float(x) * f for x, f in zip(t.strip().replace(',', '.').split(':'), (3600, 60, 1)))
                    for t in lines[1].split('-->'))
            text = re.sub(r'<[^>]+>', '', ' '.join(lines[2:]))
            out.append((a, b, text, films_voix.words(text)))
    return out


class Finder:
    def __init__(self):
        films_voix.subtitles()                      # extrait les .srt manquants
        self.windows, self.index = [], collections.defaultdict(set)
        for key in films_voix.FILMS:
            subs = srt(key)
            for i in range(len(subs)):
                for n in (1, 2, 3):
                    if i + n <= len(subs):
                        part = subs[i:i + n]
                        self.windows.append((key, part[0][0], part[-1][1], ' / '.join(p[2] for p in part),
                                             sum((p[3] for p in part), [])))
        for j, w in enumerate(self.windows):
            for x in set(w[4]):
                self.index[x].add(j)

    def sentence(self, s):
        """[(score, j)] des passages des films qui contiennent la phrase."""
        w = films_voix.words(s)
        if len(w) < 3:
            return []
        cand = collections.Counter(j for x in set(w) if len(self.index[x]) < 400 for j in self.index[x])
        scored = []
        for j, _ in cand.most_common(60):
            sub = self.windows[j][4]
            # phrase courte : le passage doit lui ressembler en entier (« What are you doing? » n'est pas
            # « What on earth are you doing here? »)
            score = (films_voix.contained(w, sub) if len(w) >= LONG_SENTENCE else
                     difflib.SequenceMatcher(None, w, sub, autojunk=False).ratio())
            if score >= THRESHOLD:
                scored.append((score, -len(sub), j))
        return [(s, j) for s, _, j in sorted(scored, reverse=True)]     # le meilleur, puis le plus court

    def text(self, vo):
        """(film, début, fin, couverture, VO des films) ou None."""
        sents = [(s, len(films_voix.words(s))) for s in sentences(vo)]
        total = sum(n for _, n in sents)
        if not total:
            return None
        hits = [(s, n, self.sentence(s)) for s, n in sents]
        hits = [(s, n, h) for s, n, h in hits if h]
        if not hits:
            return None
        # le film qui explique le plus de mots ; dans ce film, la place de chaque phrase la plus proche des autres
        best = None
        for film in {self.windows[j][0] for _, _, h in hits for _, j in h}:
            per = [(n, [self.windows[j] for _, j in h if self.windows[j][0] == film]) for _, n, h in hits]
            per = [(n, c) for n, c in per if c]
            anchor = max(per, key=lambda x: x[0])[1][0][1]
            # pour chaque phrase, le meilleur passage (le plus court à score égal) à moins de 90 s de l'ancre
            chosen = [(n, next((w for w in c if abs(w[1] - anchor) < 90), None)) for n, c in per]
            chosen = [(n, w) for n, w in chosen if w]
            covered = sum(n for n, _ in chosen)
            if best is None or covered > best[0]:
                best = (covered, film, chosen)
        covered, film, chosen = best
        if covered / total < COVER or max(n for n, _ in chosen) < LONG_SENTENCE and covered < total:
            return None
        if max(n for n, _ in chosen) < LONG_SENTENCE and total < 4:
            return None
        ws = sorted({(w[1], w[2], w[3]) for _, w in chosen})
        return film, ws[0][0], max(w[1] for w in ws), covered / total, ' / '.join(w[2] for w in ws)


def transcribe_all(found):
    import films_texte
    by_film = collections.defaultdict(list)
    for r in found:
        by_film[r['film']].append(r)
    model = None
    for film, rows in by_film.items():
        path = films_voix.film_path(film)
        spans = [(float(r['temps (s)']), r['_fin'] - float(r['temps (s)'])) for r in rows]
        wins = films_texte.windows(spans)
        print(f'{os.path.basename(path)} : {len(rows)} textes, {len(wins)} fenêtres, '
              f'{sum(b - a for a, b in wins) / 60:.0f} min', flush=True)
        if model is None:
            model = films_texte.load_model()
        words, subs = films_texte.transcribe(path, wins, model), films_texte.subtitles(path)
        for r in rows:
            t = float(r['temps (s)'])
            r['FR doublage'] = films_texte.text_between(words, t, r['_fin'] - t)
            r['sous-titres FR'] = films_texte.subs_between(subs, t, r['_fin'] - t)


def write(path, rows):
    with open(path, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=COLS, delimiter=';', extrasaction='ignore')
        w.writeheader()
        w.writerows(rows)


def main(whisper=True):
    os.makedirs(OUT, exist_ok=True)
    rows = collect()
    print(f'{len(rows)} textes dans {len(campaign_maps())} cartes : '
          f'{dict(collections.Counter(r["source"].split("/")[0] for r in rows))}', flush=True)
    finder, found = Finder(), []
    for r in rows:
        hit = finder.text(r['VO'])
        if hit:
            film, a, b, cover, eng = hit
            r.update({'film': film, 'temps (s)': f'{a:.2f}', '_fin': b, 'couverture': f'{cover:.2f}',
                      'VO des films': eng})
            found.append(r)
    write(os.path.join(OUT, 'textes.csv'), rows)
    print(f'{len(found)} textes retrouvés dans les films : '
          f'{dict(collections.Counter(r["film"] for r in found))}', flush=True)
    if whisper:
        transcribe_all(found)
    found.sort(key=lambda r: (r['film'], float(r['temps (s)'])))
    write(os.path.join(OUT, 'films.csv'), found)
    print(f'-> {os.path.join(OUT, "films.csv")}')


def apply(reviewed):
    """Reporte la colonne FR (lignes « changé » = oui) dans lotr.str, les map.str et repliques.csv."""
    new = {r['id']: r['FR'].strip() for r in doublage.read(reviewed)
           if r.get('changé', '').strip().lower() == 'oui' and r.get('FR', '').strip()}
    by_src = collections.defaultdict(dict)
    for rid, text in new.items():
        src, key = rid.split('|', 1)
        by_src[src][key] = text
    hist = os.path.join(OUT, 'avant')
    os.makedirs(hist, exist_ok=True)
    n = 0
    for src, texts in by_src.items():
        if src == 'repliques':
            shutil.copy(DUBBING, os.path.join(doublage.ROOT, 'work', 'doublage', 'historique',
                                              'repliques_avant_films_campagne.csv'))
            table = doublage.read(DUBBING)
            for r in table:
                t = texts.get(r['fichier'].lower())
                if t and t != r['FR']:
                    r['FR'] = t
                    r['remarque'] = ('texte des films (films_campagne.py) ; ' + r['remarque']).strip(' ;')
                    n += 1
            doublage.write(DUBBING, table)
            continue
        path = os.path.join(doublage.ROOT, 'lotr.str' if src == 'lotr.str' else os.path.join('maps', 'maps', src,
                                                                                             'map.str'))
        shutil.copy(path, os.path.join(hist, re.sub(r'[^\w.]+', '_', src) + '.str'))
        f = strfile.read(path)
        for e in f.entries:
            t = texts.get(e.lkey)
            if t is None or len(e.values) != 1:
                continue
            line = rules.french_typography('"' + t.replace('"', '') + '"')
            i = e.body.index(e.values[0])
            if e.body[i].strip() != line:
                e.body[i] = re.match(r'\s*', e.body[i])[0] + line
                n += 1
        strfile.write(path, f.items)
    print(f'{n} textes remplacés ({", ".join(f"{s} : {len(t)}" for s, t in by_src.items())}) ; '
          f'anciens fichiers dans {hist}')


if __name__ == '__main__':
    if '--applique' in sys.argv:
        apply(sys.argv[sys.argv.index('--applique') + 1])
    else:
        main(whisper='--sans-whisper' not in sys.argv)
