# Onglet « Agents » : architecture (proposée le 27/12/2026, étape A validée le 28/12 avec conditions)

**Origine.** Demande du 27/12 : un nouvel onglet, 3 fonctions, 5 agents.
- Agent 1 : le marché.
- Agent 2 : la macro et la géopolitique.
- Agent 3 : saisonnalité, probabilités, bilan, prudence.
- Agent 4 : non décrit ; proposé en contradicteur.
- Agent 5 : la décision.
- Principe : amélioration continue, cible de 95 % sur 100 décisions.

**Validation du 28/12.** L'architecture est validée pour l'étape A seulement (journal des décisions, notation, agent 3), avec les 12 conditions ci-dessous, qui priment sur tout le reste du document.

## Les 12 conditions de l'étape A (28/12)

1. Ce document est commité pour être relu.
2. Pas d'onglet visible à l'étape A. Une maquette sera validée avant l'étape d'affichage.
3. **Journal non modifiable.**
   - Chaque lecture est publiée avant son échéance, avec : heure, cours de départ, sens, probabilité, raisons, votes et version des règles.
   - Une lecture passée n'est jamais effacée ni corrigée.
   - Les abstentions sont comptées.
4. **Échéance.**
   - Elle tombe 24 h de marché après le cours de départ, week-ends et jours fériés exclus.
   - Un mouvement plus petit que le spread habituel est « nul » et compté à part.
5. **Test sur le passé d'abord**, pour les règles Python.
   - Sur 5 ans, en avançant dans le temps, uniquement avec les données connues à chaque date (dates de publication, jamais de valeur révisée).
   - Les votes de l'IA ne sont pas testés sur le passé, car elle peut le connaître.
   - Résultats passés et réels ne sont jamais mélangés.
6. **Trois références simples**, toujours : le hasard, « suivre la tendance », « toujours le même sens ». Si un agent ne les bat pas, le site le dit.
7. **Poids des agents** égaux et fixes jusqu'à 100 lectures notées par agent. Ensuite, ajustement lent et borné, jamais sur moins de 100 cas.
8. **Chance de réussite.**
   - Elle vient des fréquences mesurées, ramenée vers 50 % quand il y a peu de cas.
   - Avant 100 lectures notées : « historique insuffisant ».
   - Affichés avec : la marge d'erreur, le score de Brier et le mouvement moyen net de spread.
9. **Un seul pari par thème.** Trois lectures sur le même dollar comptent comme un seul pari : au plus une lecture par thème dollar et par jour.
10. **Saisonnalité sur 20 ans** : simple contexte, poids faible. Beaucoup de mois et de paires sont testés à la fois, donc certains résultats sortiraient par hasard : on corrige pour les tests multiples.
11. **IA** : un seul appel groupé par jour, après la Synthèse et le documentaire. Sans réponse, l'agent fonctionne en Python seul.
12. **Aucun ordre** : jamais « entrée », « stop », « objectif », « LONG », « SHORT ».

Également à faire dans le même lot :
- indice de surprise : signaler les publications fortes ou moyennes sans réel ;
- lire à la source les publications faibles déjà couvertes ;
- confirmer le compte rendu du FOMC du 30/12 par le calendrier officiel de la Fed ;
- corriger la date EIA inconnue, qui laisse les engrenages en rouge.

**Rapport attendu.** Les résultats du test sur le passé, par agent et par paire, face aux trois références, avec le nombre de cas et la marge d'erreur. Si rien ne bat le hasard, le dire clairement et ne pas lancer l'étape B.

## Comment l'étape A applique ces conditions

### Temps de marché et échéance (condition 4)

- **Journée de cotation** : de 17:00 à 17:00, heure de New York (convention du marché des changes ; heure d'été américaine incluse).
- **Marché fermé** :
  - du vendredi 17:00 au dimanche 17:00 (New York) ;
  - les journées du 25/12 et du 01/01.
- **Échéance** : cours de départ + 24 h de marché.
  - Une lecture du jeudi 24/12/2026 à 09:00 UTC arrive à échéance le lundi 28/12 à 09:00 UTC.
  - Une lecture du vendredi à 09:00 UTC arrive à échéance le lundi suivant à 09:00 UTC.
- **Spread habituel** : spread moyen publié par IG, relevé le 27/12/2026 (lundi 00:00 – vendredi 22:00 GMT, 12 semaines jusqu'au 08/01/2021 ; jusqu'au 29/05/2020 pour AUD/USD).
  - C'est une référence ancienne et publique, à remplacer par les spreads de ton courtier (`config.yaml`, `agents.spreads`).
  - Aucune source gratuite ne donne l'écart achat-vente en direct : Twelve Data ne le fournit pas, et l'estimer à partir des bougies donne de 0 à 22 pips pour EUR/USD selon l'unité de temps, ce qui le rend inutilisable.
- **Notation** :
  - **juste** si la paire a bougé dans le sens lu de plus que le spread ;
  - **fausse** si elle a bougé d'autant dans l'autre sens ;
  - **nulle** entre les deux, comptée à part ;
  - pas de cours à l'échéance : « non notable », compté à part.

### Journal (condition 3)

- **Fichiers** :
  - `docs/data/agents/journal.jsonl` : une ligne par lecture, ajout seulement ;
  - `docs/data/agents/notes.jsonl` : une ligne par notation, ajout seulement.
- **Empreintes** : chaque ligne porte l'empreinte SHA-256 de la précédente. Une ligne effacée, modifiée ou insérée casse la chaîne ; le run le détecte, refuse d'écrire et alerte.
- **Notation** : elle s'écrit dans un fichier à part, jamais dans la lecture.
  - Elle vérifie dans l'historique git que la lecture figurait dans un commit antérieur à son échéance.
  - Sinon la lecture est notée « publiée trop tard » et exclue du bilan.
  - Si l'historique est indisponible, la notation porte « publication non vérifiée ».
- **Contenu d'une lecture** :
  - heure d'émission, heure et source du cours de départ, échéance ;
  - sens (hausse, baisse ou abstention avec sa raison), probabilité ou « historique insuffisant » ;
  - raisons, votes de chaque agent, références ;
  - spread retenu et version des règles.

### Agents à l'étape A

- **Journal en direct.**
  - Les votes de l'agent 3 (saisonnalité) et les trois références y sont publiés et notés.
  - Les règles Python des agents 1 et 2 sont testées sur le passé seulement. Elles n'entreront dans le journal en direct qu'avec l'étape B, si le test le justifie et si tu la lances.
  - Une décision combinée demande l'accord d'au moins deux sources. À l'étape A, il n'y a donc que des abstentions, toutes comptées.
- **Agent 1 (marché, règles v1, prix seulement)** :
  - **hausse** si le cours est au-dessus de la moyenne 50 j, elle-même au-dessus de la 200 j, et le RSI 14 sous 70 ;
  - **baisse** dans le cas symétrique (RSI 14 au-dessus de 30) ;
  - sinon abstention.
- **Agent 2 (macro, règles v1)** : vote selon la variation sur 3 mois de l'écart de taux directeurs entre les deux devises. Il s'abstient si cet écart n'a pas bougé.
  - Source : la BRI, série officielle WS_CBPOL, téléchargée en fichier groupé. Un taux directeur n'est jamais révisé ; il est daté de son entrée en vigueur.
  - Sur 5 ans, ni les rendements à 2 ans (1 an d'historique seulement) ni les surprises (pas de consensus d'époque) ne sont disponibles : « n/d » sur le passé.
- **Agent 3 (saisonnalité, poids faible : 0,5 contre 1)** :
  - test du mois en cours, paire par paire, sur les 20 années précédentes (cours Fed H.10 via FRED) ;
  - les 120 tests (10 paires × 12 mois) sont corrigés par Benjamini-Hochberg au seuil de 5 % ;
  - il vote seulement si l'effet résiste à cette correction.
- **Références** :
  - hasard : 50 %, test binomial exact ;
  - « suivre la tendance » : sens de la variation sur 20 séances ;
  - « toujours le même sens » : le meilleur des deux sens constants, choisi après coup. C'est une référence exigeante.
  - La comparaison se fait sur les mêmes cas (test de McNemar exact). Toutes les comparaisons sont corrigées ensemble (Benjamini-Hochberg).
- **Poids (condition 7)** : 1, 1 et 0,5, fixes jusqu'à 100 lectures notées par agent.
  - Ensuite, une fois par mois, le poids va 10 % du chemin vers sa cible.
  - La cible est bornée entre la moitié et une fois et demie le poids de départ, et calculée sur au moins 100 cas.
- **Prudence (condition 9)** : au plus une lecture par devise et par jour (le dollar compris), 3 par jour au plus.
- **Chance de réussite (condition 8)** :
  - (justes + 25) / (justes + fausses + 50), mesurée sur les lectures notées du même monde (passé ou réel, jamais mélangés) ;
  - « historique insuffisant » avant 100 lectures notées ;
  - affichée avec l'intervalle de Wilson, le score de Brier (comparé à 0,25 pour « toujours 50 % ») et le mouvement moyen net de spread.

### Calendrier

- **Émission** : une fois par jour ouvré, au premier complément après 09:00 UTC, après la Synthèse. Le cours de départ est la clôture de la dernière bougie de 30 min de Twelve Data.
- **Notation** : à chaque run, pour les lectures échues.
- **Week-end** : pas de lecture.

## Suite (non lancée)

| Étape | Contenu |
|---|---|
| B | Agents 1 et 2 dans le journal en direct, plus un appel d'IA groupé par jour (condition 11) |
| C | Agent 4 (contradicteur) et texte de l'agent 5 |
| D | Onglet, après validation d'une maquette |
| E | Ajustement des poids, au-delà de 100 lectures notées par agent |

- **Rappel sur les 95 %** : au hasard, une lecture de direction à 24 h réussit une fois sur deux, et un système sérieux est de l'ordre de 52 à 60 %. Le bilan affichera la cible à côté de la vraie mesure.
- **Rappel sur le quota d'IA (constat du 27/12)** : Gemini a donné 9, 4, 3 puis 21 réponses par jour du 21 au 24/12, et le secours Groq atteint son plafond chaque jour. D'où un seul appel groupé par jour, avec repli en Python.
