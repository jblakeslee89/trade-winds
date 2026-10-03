| check | finding |
|---|---|
| legacy GBM target | y = hand-written score formula (base by stint count + modifiers + N(0,0.4) noise) on 3000 randomly generated profiles; no real IL outcome used (injury_model._generate_training_data, unchanged since 2ea832b) |
| draft-day inputs | draft_values._add_injury_info called model.score(il_stints=0, no age): label varied only with position and projected workload |
| draft-day label spread (relevant set) | {'Low': 490, 'Moderate': 62} |
| current real-outcome model | logistic on prior1/prior2/pos/age, trained [2023, 2024, 2025] (CV AUC 0.6045); InjuryRiskModel.score prefers it since July 2026 |
