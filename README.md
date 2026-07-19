# Hector bot

Bot Telegram **totalement autonome** pour les équipes Protection Civile d'un
festival : localisation des structures du site (liens Google Maps + QR code) et
programme limité à quatre catégories — concerts, restauration, stands pour les
festivaliers, horaires du site. **Rien d'autre n'est accessible** : la
restriction est appliquée dans le code (whitelist d'outils + whitelist de
catégories), pas seulement dans le prompt.

Aucune base de données : le bot sert les snapshots **`data/structures.json`**
(structures du site avec leurs coordonnées) et **`data/schedule.json`**
(programme des 4 catégories), embarqués dans le repo — c'est l'unique source de
vérité. Les distances sont calculées en Python (haversine — à vol d'oiseau,
comme annoncé aux utilisateurs). Il ne lui faut que :

- une clé API Gemini ;
- un token de bot Telegram (@BotFather).

## Installation

```bash
cd hector-bot
uv sync                # ou : python -m venv .venv && .venv/bin/pip install -e .
cp .env.example .env   # remplir GEMINI_API_KEY + TELEGRAM_BOT_TOKEN (+ allowlist)
uv run python -m hector
```

Sur **Windows** (sans `uv`), le venv place les exécutables dans `Scripts\`
et non `bin/` :

```powershell
python -m venv .venv; .venv\Scripts\pip install -e .
copy .env.example .env   # remplir GEMINI_API_KEY + TELEGRAM_BOT_TOKEN (+ allowlist)
.venv\Scripts\python -m hector
```

⚠️ **Un seul long-poller par token** : ne lance jamais deux Hector en même
temps (manuel + service), Telegram renverrait des 409.

## Service systemd (utilisateur)

```bash
cp deploy/hector-bot.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now hector-bot
journalctl --user -u hector-bot -f
```

## Mettre à jour les données (structures / programme)

Les données vivent uniquement dans `data/*.json` (aucune base). Les structures
se mettent à jour depuis les couches uMap du festival via
`scripts/import_umap.py` (une couche = un type ; réimporter remplace ce type) :

```bash
UMAP_COOKIE='csrftoken=…; cf_clearance=…' uv run python scripts/import_umap.py \
    --url https://umap.…/fr/datalayer/<id>/<uuid>/ --type toilets
systemctl --user restart hector-bot   # recharge les snapshots
```

`data/schedule.json` (le programme) est un instantané édité directement. Après
toute modification d'un JSON, relancer le service pour recharger les snapshots.

## Onboarding d'un secouriste

1. Installer Telegram, ouvrir t.me/<le-bot> et envoyer `/start`.
2. Le bot répond avec l'identifiant du chat → l'ajouter à
   `ALLOWED_CHAT_IDS` dans `.env` (séparés par des virgules) et redémarrer.
3. Renvoie `/start` : message de bienvenue, c'est prêt.

## Fonctionnalités

- Questions structures : « Où se trouve la safe zone site ? », « PS le plus
  proche de la scène Glenmor ? »
- Position GPS partagée (📎 → Position, valable 15 min) puis « WC les plus
  proches ? »
- Programme : « Qui joue ce soir sur Kerouac ? », « À quelle heure ouvre la
  crêperie ? »
- QR code automatique quand la réponse contient exactement un lien Maps —
  à faire scanner au festivalier.
- Distances à vol d'oiseau (annoncé dans les réponses).
- Mémoire par chat : ~10 échanges, purgée après 1 h d'inactivité, `/reset`.
- **`log.txt`** : une entrée par requête — émetteur, temps de réponse, tokens
  in/out, modèle Gemini, question et réponse.

## Tests

```bash
uv run pytest   # 100 % hors-ligne, aucune base ni réseau requis
```
