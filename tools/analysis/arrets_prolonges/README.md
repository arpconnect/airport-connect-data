# Arrêts prolongés : scripts d'analyse (relevé des 7 au 14 décembre 2026)

Lisent les captures brutes du service « Prochains passages » (`tools/pipeline/siri_capture.py`, branche `captures`
du dépôt public : `git show origin/captures:captures/bus351-p1.jsonl.gz > bus351-p1.jsonl.gz`). Bibliothèque standard.

| Script | Mesure |
|---|---|
| `holds.py CODE_C TRANCHES…` | arrêts prolongés lus au quai (séries d'enregistrements « à quai »), rejeu de l'affichage : règle actuelle et règles étudiées |
| `uncertain.py CODE_C TRANCHES…` | part du temps d'affichage d'un véhicule retenu où sa présence n'est plus prouvée, selon la durée d'attente |
| `downstream_rec.py CODE_C TRANCHES…` | délai avant qu'un quai suivant reçoive un enregistrement plus récent |
| `lastrec.py CODE_C TRANCHES…` | le dernier enregistrement d'un arrêt prolongé se distingue-t-il des autres ? |

Codes C : 351 `C01299`, 350 `C01298`, 183 `C01204`. Résultats et décision : `docs/releve-arrets-prolonges.md`.
