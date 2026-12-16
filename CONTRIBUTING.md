# Contribuer à yamcps

Ce document s’adresse aux développeurs du moteur et des connecteurs. Pour installer et utiliser
yamcps, consulter le [README](README.md).

- [Environnement](#préparer-son-environnement)
- [Conventions](#style-et-conventions)
- [Tests et couverture](#tests-et-couverture)
- [Vérifications](#vérifications-avant-une-pull-request)
- [Intégration continue](#intégration-continue)
- [Contribution](#proposer-une-modification)
- [Publication](#publication-du-package)
- [Objectifs et limites](#objectifs-et-limites)
- [Organisation et démarrage](#organisation-et-démarrage)
- [Contrat des connecteurs](#écrire-un-connecteur)
- [Points d’extension des plugins](#points-dextension-des-plugins-à-partir-de-yamcps-060)
- [Tester un connecteur](#tester-un-connecteur-yamcpstesting)
- [Configuration non secrète](#configurations-non-secrètes-des-plugins)
- [Secrets](#authentification-des-api)
  - [Secrets conditionnels](#secrets-conditionnels-à-partir-de-yamcps-040)
  - [Sources dans l’API Python](#sources-de-secrets-dans-lapi-python)
  - [Sécurité du coffre](#sécurité-et-exploitation-du-coffre)
- [Skills](#skills)
- [Distribution et compatibilité](#distribution-et-compatibilité)
- [RAG](#recherche-documentaire-et-rag-plugin-yamcps-core-rag)
- [Démonstration des secrets](#essayer-le-plugin-de-démonstration-des-secrets)
- [Logs](#logs-du-moteur-et-des-connecteurs)
- [Présentation CLI](#présentation-cli-et-édition-interactive)

## Préparer son environnement

Python 3.12 ou supérieur est requis. Depuis la racine du dépôt :

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]' -e plugins/yamcps-demo -e plugins/yamcps-demo-secrets
python -m pip install radon bandit coverage
```

Les dépendances de développement actuelles incluent Ruff, mypy, pytest et les outils de
construction. Radon, Bandit et Coverage doivent pour l’instant être installés séparément. Les
vérifications de développement s’exécutent en local et sont rejouées par l’intégration continue sur
chaque pull request (voir [Intégration continue](#intégration-continue)). Le workflow de publication
décrit ci-dessous publie uniquement la distribution de base.

## Style et conventions

- Suivre PEP 8 ; utiliser Ruff pour le formatage et le lint, avec la configuration
  du dépôt (Python 3.12, longueur de ligne de 100 caractères).
- Nommer fonctions et variables en `snake_case`, classes en `PascalCase`,
  constantes en `UPPER_CASE` et modules en minuscules.
- Ajouter des annotations de types aux interfaces publiques et conserver la
  vérification stricte de mypy.
- Documenter toutes les fonctions et méthodes publiques avec des docstrings au
  format Google (`Args`, `Returns`, `Raises` lorsque pertinents). Ajouter des
  exemples d’utilisation quand ils clarifient le comportement.
- Garder le contrat des connecteurs minimal ; respecter les noms `yamcps-<nom>`,
  `yamcps_<nom>` et les préfixes d’outils décrits dans la section [Écrire un connecteur](#écrire-un-connecteur).

Exemple de docstring :

```python
def normalize_message(message: str) -> str:
    """Remove surrounding whitespace from a message.

    Args:
        message: Text supplied by the caller.

    Returns:
        The message without surrounding whitespace.
    """
    return message.strip()
```

## Tests et couverture

Écrire des tests pour toute nouvelle fonctionnalité et des tests de régression pour les corrections.
Utiliser `unittest.TestCase` pour les nouveaux tests synchrones et
`unittest.IsolatedAsyncioTestCase` pour les tests asynchrones. Les modules de tests portent le nom
`test_*.py`.

La suite existante repose sur pytest et pytest-asyncio. Elle reste exécutée pendant la transition ;
pytest sait aussi collecter les classes unittest. Ne pas supprimer ses tests ni présenter la
migration comme terminée. Les nouveaux tests unittest doivent également être exécutables avec le
runner standard.

Maintenir une couverture de lignes **strictement supérieure à 80 %** sur le cœur et tous les plugins
du dépôt :

```sh
coverage run --source=yamcps,yamcps_demo,yamcps_demo_secrets -m pytest -q
coverage report --show-missing --fail-under=81
python -m unittest discover -s tests -p 'test_*.py'
```

Le runner unittest seul ne collecte pas les fonctions pytest existantes : son succès ne remplace pas
celui de la suite complète. Le test HTTP nécessite de pouvoir ouvrir un port loopback.

## Vérifications avant une pull request

```sh
ruff format --check src plugins .github/workflows tests
ruff check src plugins .github/workflows tests
mypy src plugins/*/src .github/workflows
radon cc src plugins/*/src .github/workflows -s -a
bandit -r src plugins/*/src .github/workflows
coverage run --source=yamcps,yamcps_demo,yamcps_demo_secrets -m pytest -q
coverage report --show-missing --fail-under=81
python -m unittest discover -s tests -p 'test_*.py'
python -m build
python -m build plugins/yamcps-demo --outdir plugins/yamcps-demo/dist
python -m build plugins/yamcps-demo-secrets --outdir plugins/yamcps-demo-secrets/dist
python -m pip install twine
python -m twine check --strict dist/* plugins/*/dist/*
```

Radon sert à repérer la complexité : privilégier des fonctions simples et expliquer dans la PR toute
complexité élevée ajoutée. Aucun seuil bloquant Radon n’est configuré actuellement. Examiner les
résultats Bandit ; corriger les problèmes ou documenter précisément les exceptions justifiées.
Signaler les vérifications non exécutées au lieu de les déclarer réussies.

### Intégration continue

Le workflow `.github/workflows/ci.yaml` s’exécute sur chaque pull request vers `main`, sur chaque
push sur `main` et à la demande. Il reprend les commandes ci-dessus :

- job `checks`, sur Python 3.12 et 3.13 : Ruff (format et lint), mypy strict, Radon, Bandit,
  pytest sous Coverage avec `--fail-under=81`, puis `python -m unittest discover` ;
- job `build` : construction du package de base et des deux plugins de démonstration, puis
  `twine check --strict`.

Radon est informatif, faute de seuil bloquant. Bandit affiche son rapport complet puis échoue sur
toute alerte de sévérité moyenne ou plus ; les alertes de faible sévérité restent visibles dans le
journal et doivent être examinées et documentées comme indiqué ci-dessus. Ce workflow ne dispose
que du droit `contents: read` et ne publie rien. Toute nouvelle commande de validation ajoutée à
cette section doit aussi l’être au workflow.

## Proposer une modification

1. Créer une branche dédiée et garder la modification centrée sur un objectif.
2. Ajouter ou mettre à jour les tests et la documentation concernée.
3. Exécuter les vérifications applicables et consulter le diff.
4. Ouvrir une pull request décrivant le problème, le comportement obtenu et les
   validations effectuées, avec leurs éventuelles limites.

Mettre à jour `README.md` pour la présentation et l’utilisation, et `CONTRIBUTING.md` pour le
développement, l’architecture et les contrats. Les instructions aux agents sont dans `AGENTS.md`. Ne
jamais committer de secrets ni de fichiers de configuration contenant des tokens.

## Publication du package

Le nom `yamcps` est réservé pour le projet. Les plugins `yamcps-<nom>` sont des packages
indépendants et **ne sont pas publiés** par `.github/workflows/workflow.yaml`.

Configurer une fois le Trusted Publisher du projet PyPI `yamcps` avec :

- propriétaire GitHub : `JoReci2` ;
- dépôt : `yamcps` ;
- nom du workflow : `workflow.yaml` ;
- environnement : `pypi`.

Créer également l’environnement GitHub `pypi` dans les paramètres du dépôt. Aucun token PyPI n’est
requis : seul le job de publication reçoit le droit OIDC `id-token: write`. Les opérations de
construction n’ont pas ce droit. Référence : [Trusted Publishers de
PyPI](https://docs.pypi.org/trusted-publishers/adding-a-publisher/).

Pour une release, après revue et intégration sur `main` :

1. Créer un tag `v<version>` sur un commit intégré dans `main`, par exemple
   `v0.2.0`. La version est calculée depuis Git par `hatch-vcs` : aucune modification
   de `pyproject.toml` ou du serveur n’est nécessaire. Le tag `v0.2.0` produit la
   version Python/PyPI `0.2.0` (sans le préfixe `v`).
2. Depuis le checkout propre de ce tag, construire et vérifier le package de base :

   ```sh
   python -m pip install build twine packaging
   python -m build --outdir dist/base .
   python .github/workflows/verify_release.py dist/base --tag v0.2.0
   python -m twine check --strict dist/base/*
   ```

   Utiliser un dossier de sortie vide pour chaque construction de release.
3. Pousser le tag, puis publier la release GitHub correspondante pour déclencher
   la construction et la publication PyPI.

Le workflow accepte les formats PEP 440 suivants, avec un préfixe `v` obligatoire
pour les tags Git :

| Type de version | Version Python | Tag Git |
| --- | --- | --- |
| Finale | `1.2.0` | `v1.2.0` |
| Développement | `1.2.0.dev1` | `v1.2.0.dev1` |
| Alpha | `1.2.0a1` | `v1.2.0a1` |
| Bêta | `1.2.0b1` | `v1.2.0b1` |
| Candidate à la publication | `1.2.0rc1` | `v1.2.0rc1` |
| Post-release | `1.2.0.post1` | `v1.2.0.post1` |
| Deux composantes | `23.12` | `v23.12` |
| Une composante | `42` | `v42` |

La validation compare les versions selon PEP 440 pour le wheel et le sdist.
Les variantes équivalentes sont acceptées : `v0.4.0dev1` et `v0.4.0.dev1`
correspondent à la version normalisée `0.4.0.dev1` des archives.
Elle refuse les versions différentes du tag, y compris les versions de développement
inférées entre deux tags, ainsi que tout suffixe local (`+g123`, par exemple).
Une release stable `v0.4.0` ne peut donc pas publier une archive `0.4.0.dev1`.
Les epochs (`1!1.0`) et les post-releases de préversions (`1.2.0a1.post1`,
par exemple) sont explicitement refusées.
Les tests construisent le wheel et le sdist de chacun des huit formats, puis
reconstruisent le wheel depuis chaque sdist sans Git.

Les builds depuis Git nécessitent les tags et l’historique complet (éviter les clones superficiels).
Entre deux tags ou avec des modifications locales, `hatch-vcs` (schéma `only-version`) reprend la
version du dernier tag et y ajoute un label local, par exemple `0.4.2.dev1+g1a2b3c4` ou
`0.4.2.dev1+g1a2b3c4.d20261202`. Le schéma par défaut est écarté car il ne sait pas incrémenter un
tag de développement comme `v0.4.2dev1`, ce qui rendait tout commit suivant impossible à construire.
La vérification de release refuse de publier une version qui diffère du tag après normalisation
PEP 440 ou qui porte un label local.
Le sdist contient les métadonnées nécessaires pour reconstruire le wheel sans Git. Une copie des
sources sans `.git` ni métadonnées de sdist ne permet pas de déterminer la version.
Le serveur annonce la version des métadonnées du package installé ; réinstaller le package après
un changement de tag, y compris en mode éditable.
Référence : [hatch-vcs](https://github.com/ofek/hatch-vcs).

Le workflow de publication s’exécute uniquement sur une release publiée, jamais sur une PR ou un simple push. Il
vérifie l’appartenance du commit à l’historique de `main`, construit uniquement le projet racine,
puis exige exactement un wheel et un sdist dont les métadonnées déclarent `yamcps` et la version du
tag. Il transmet uniquement ces deux archives au job de publication. Les plugins ne sont ni
construits ni téléversés par ce workflow. Le sdist de base conserve uniquement les deux plugins de
démonstration pour ses tests ; aucun plugin métier externe n’y est embarqué.

Les versions PyPI sont immuables : augmenter la version pour chaque publication. Ne déclencher
aucune release ni publication sans instruction explicite.

## Objectifs et limites

Fournir un serveur MCP extensible avec un contrat de connecteur minimal et une distribution Python
standard. Le cœur `yamcps` et les plugins `yamcps-<nom>` sont des packages indépendants. Le serveur
utilise stdio ou HTTP (loopback par défaut, toutes les interfaces seulement avec `--allow-remote`),
sans rechargement à chaud ni installation de skills chez le client.

### Vue des composants

Les schémas de ce guide utilisent Mermaid et sont lisibles directement sur GitHub.
Les connecteurs s’exécutent dans le même processus que le moteur ; leur distribution
séparée ne constitue pas une isolation d’exécution.

```mermaid
flowchart TB
    client["Client MCP / assistant"]
    subgraph process [Processus yamcps]
        cli["CLI : sélection et transport"]
        discovery["connectors : découverte et chargement"]
        composition["server : composition et configuration"]
        mcp["StrictServer / SDK MCP : outils, ressources et prompts"]
        plugins["Connecteurs sélectionnés : packages yamcps-* indépendants"]
        skills["SkillCatalog : index et ressources de fichiers"]
        cli --> discovery
        discovery --> plugins
        cli --> composition
        composition --> plugins
        composition --> mcp
        plugins -->|register| mcp
        plugins -->|skill_roots facultatif| skills
        skills --> mcp
        composition -->|configure_peers facultatif| plugins
    end
    client <-->|stdio ou HTTP loopback| mcp
```

## Organisation et démarrage

- `src/yamcps/cli.py` : commandes, sélection des connecteurs et transport.
- `src/yamcps/cli_parser.py` : arbre argparse et textes du `--help`, en anglais : chaque
  commande, action et option a une aide courte à l’impératif, sans point final, et les
  valeurs par défaut utiles sont affichées. `tests/test_cli_help.py` parcourt l’arbre et
  échoue si une aide manque ou dépasse 80 colonnes.
- `src/yamcps/client_config.py` : génération pure (sans E/S) des configurations clients
  `mcpServers` et `vscode` à partir d’un chemin d’interpréteur Windows ou Unix ; le token
  HTTP n’y figure jamais (`<token>` ou saisie masquée VS Code). Couvert par
  `tests/test_client_config.py`.
- `src/yamcps/doctor.py` : diagnostics de `yamcps doctor` (Python, plugins, configurations,
  secrets, token HTTP, `doctor_checks()` des plugins, commandes `yamcps.cli`). Chaque vérification
  renvoie des `Check` sans valeur secrète ; aucun appel réseau, aucune modification du coffre ou
  de la configuration. Les plugins sont chargés un par un pour signaler chaque erreur. Couvert par `tests/test_doctor.py`.
- `src/yamcps/http_auth.py` : token Bearer HTTP (chargement, rotation, robustesse) et
  lancement de l’application HTTP. Couvert par `tests/test_http_auth.py`.
- `src/yamcps/http_security.py` : garde-fous d’exposition HTTP (`--allow-remote`,
  validation de l’en-tête `Origin`). Couvert par `tests/test_http_security.py`.
- `src/yamcps/connectors.py` : contrat structurel et découverte des entry points.
- `src/yamcps/server.py` : composition des connecteurs et du catalogue de skills.
- `src/yamcps/configs.py` : résolution et stockage des configurations non secrètes.
- `src/yamcps/onboarding.py` : sélection et collecte des secrets requis.
- `src/yamcps/vault.py` : stockage chiffré des secrets.
- `src/yamcps/registry.py` : refus des enregistrements en double.
- `src/yamcps/skills.py` : indexation des fichiers et extension MCP Skills.
- `src/yamcps/testing` : kit de test public pour les auteurs de plugins (voir
  [Tester un connecteur](#tester-un-connecteur-yamcpstesting)). Jamais importé par le serveur.
  Couvert par `tests/test_testing_kit.py` et `tests/test_demo_contracts.py`.
- `plugins/yamcps-demo` : distribution autonome servant d’exemple.
- `plugins/yamcps-demo-secrets` : exemple avec trois secrets déclarés, helpers Bearer/Basic
  et outil de statut local ne révélant aucun identifiant.
- `tests` : tests du cœur et intégrations avec le client MCP officiel.

La CLI découvre les entry points `yamcps.connectors`. Sans `--connector`, elle charge toutes les
factories par ordre alphabétique ; sinon elle charge uniquement la sélection explicite, dans l’ordre
fourni. Une découverte vide en mode automatique est une erreur expliquant qu’il faut installer un
plugin. Le chargeur vérifie les identifiants et le contrat. Après le chargement, le démarrage suit
cet ordre :

1. Résoudre les configurations non secrètes des connecteurs sélectionnés.
2. Évaluer leurs besoins conditionnels en secrets et collecter les secrets manquants.
3. Injecter les secrets avec `configure(secrets)`, puis les configurations avec
   `configure_configs(configs)`.
4. Indexer les skills, puis appeler `configure_peers(peers)` des connecteurs qui le déclarent.
5. Construire le serveur MCP et enregistrer les outils, prompts et ressources.
6. Lancer le transport choisi.

Une erreur de plugin empêche le démarrage. Les hooks facultatifs sont ignorés lorsqu’ils ne sont pas
déclarés.

Le serveur s’appuie sur le SDK officiel `mcp>=2.3,<3`. Les logs vont sur stderr pour préserver les
messages du transport stdio. HTTP écoute par défaut sur `127.0.0.1:<port>/mcp`. `serve --ip` accepte
une adresse IPv4 ou IPv6 validée avant le chargement des plugins et la transmet
au SDK ; l’option est ignorée en stdio. Les noms DNS sont refusés.
`--ip` conserve l’écoute locale pour les clients existants.

### Exposition réseau et en-tête Origin

`yamcps.http_security` regroupe les garde-fous d’exposition HTTP, appliqués avant
le chargement du token et des plugins :

- `check_listen_address(ip, allow_remote=...)` lève `HttpSecurityError` pour une
  adresse qui écoute sur toutes les interfaces (`is_all_interfaces` : `0.0.0.0`,
  `::`, `::ffff:0.0.0.0`) sans `--allow-remote`. La CLI la convertit en code 2.
  Les autres adresses, y compris d’un réseau local, restent acceptées.
- `exposure_warning(ip)` produit un avertissement WARNING (sans secret) pour toute
  adresse hors loopback, au démarrage de `serve` et dans `client`.
- `OriginMiddleware` est la couche ASGI la plus externe : sans en-tête `Origin`
  (clients de bureau), la requête continue ; une origine unique, valide et
  autorisée continue ; sinon la réponse est `403 {"error": "invalid_origin"}`
  avant l’authentification Bearer. Les origines loopback (`localhost`, `127.0.0.1`,
  `[::1]`, HTTP ou HTTPS, tout port) sont toujours autorisées ; les autres viennent
  de `--allowed-origin`, normalisées par `normalize_origin` (minuscules, port par
  défaut retiré, ni chemin, ni identifiants, ni joker). `Origin: null` est refusé.
- `sdk_transport_security(host, origins)` conserve la protection DNS rebinding du
  SDK sur loopback (contrôle `Host` étendu à l’adresse d’écoute, par exemple
  `127.0.0.2`) en alignant sa liste d’origines sur celle de yamcps : sans cela, le
  SDK refuserait les origines ajoutées par `--allowed-origin`. Hors loopback, la
  valeur `None` laisse le SDK désactiver son contrôle Host (les noms DNS joignables
  ne sont pas connus) ; le contrôle Origin de yamcps reste actif.

La spécification MCP (Streamable HTTP) demande de valider `Origin` contre le DNS
rebinding. Le SDK `mcp` 2.3 ne le fait que pour `127.0.0.1`, `localhost` et `::1`
et avec une liste figée, d’où ce middleware indépendant de l’adresse. yamcps ne
gère pas CORS : les prévalidations `OPTIONS` reçoivent 401 comme avant.

Changements de comportement : `--ip 0.0.0.0` et `--ip ::` échouent désormais sans
`--allow-remote`, et une requête navigateur d’une origine non loopback reçoit 403
quelle que soit l’adresse d’écoute.

### Authentification HTTP obligatoire

La CLI charge le token depuis la clé `YAMCPS_YAMCPS_SERVER_BEARER_TOKEN` du
coffre sélectionné, avant toute importation de plugin. Le namespace
`yamcps-server` est réservé au moteur. La commande existante
`yamcps secrets set --connector yamcps-server --name bearer-token` utilise la
saisie masquée et le chiffrement habituels, sans plugin dédié. Aucun fallback
vers l’environnement ou le fichier JSON n’est utilisé pour ce token.
Un token manquant, invalide ou un coffre illisible empêche l’écoute HTTP.
Stdio ne charge pas ce secret serveur.

`yamcps.http_auth.run_authenticated_http` construit l’application publique
`MCPServer.streamable_http_app(host=..., transport_security=...)` et ajoute les
middlewares ASGI Bearer puis Origin (le plus externe) avant de la lancer avec
Uvicorn, déjà fourni par le SDK. Son paramètre facultatif `allowed_origins`
reçoit les valeurs de `--allowed-origin`. Le cycle de vie, les sessions et les
protections réseau du SDK sont conservés. Le middleware exige exactement un
en-tête Authorization Bearer valide pour chaque requête HTTP, avant le traitement
MCP ; les méthodes GET, POST et DELETE sont toutes protégées. Les comparaisons
utilisent `hmac.compare_digest` sur des empreintes SHA-256 de longueur fixe.
Les réponses 401 ne contiennent aucune valeur reçue. Les logs d’accès Uvicorn
sont désactivés et sa configuration préserve les handlers stderr/fichier de la CLI.

`yamcps secrets rotate-token` appelle `rotate_bearer_token(vault)` : la valeur
provient de `secrets.token_urlsafe(32)` et est enregistrée, avec la clé
`YAMCPS_YAMCPS_SERVER_BEARER_TOKEN_CREATED_AT`, dans une seule transaction du
coffre. Cette clé contient la date ISO 8601 UTC suivie des 16 premiers caractères
hexadécimaux du SHA-256 du token ; `token_created_at` ignore une date dont
l’empreinte ne correspond plus au token courant (remplacement par `secrets set`
ou l’éditeur). Le token est imprimé une seule fois sur stdout avec `print`, jamais
via `logging`.

`is_weak_token` (moins de `MIN_TOKEN_LENGTH` = 32 caractères ou de
`MIN_TOKEN_DISTINCT` = 10 caractères distincts) et `token_warnings` sont la source
unique des règles de robustesse et d’âge : `serve --transport http` journalise
leurs avertissements au niveau WARNING avant la composition du serveur, selon
`--token-max-age` (défaut `DEFAULT_TOKEN_MAX_AGE_DAYS` = 90, `0` désactive l’âge),
et `yamcps doctor` les reprend avec le seuil par défaut. Ces avertissements ne
bloquent pas le démarrage et ne contiennent aucune valeur.

Ce token statique partagé ne fournit ni OAuth, ni comptes utilisateurs, ni scopes,
ni expiration automatique : l’âge déclenche seulement un avertissement. Le
renouvellement nécessite un redémarrage. Cette
exigence change le démarrage des clients HTTP existants : configurer le coffre
et l’en-tête client avant de migrer. Pour les intégrations Python, `create_server`
compose le serveur sans configurer le transport : utiliser
`load_bearer_token(vault)` et `run_authenticated_http` pour lancer HTTP avec cette
politique. Le démarrage direct du SDK reste sous la responsabilité de l’hôte.
Les signatures des connecteurs et leur comportement en stdio restent compatibles.

Bandit B105 signale les constantes `_TOKEN_KEY` et `_TOKEN_COMMAND` de
`http_auth.py` : elles contiennent respectivement le nom public d’une clé de
coffre et la commande de configuration, pas des valeurs secrètes. Ces deux
faux positifs sont examinés et conservés sans suppression du diagnostic.

### Ordre de démarrage

La résolution des valeurs précède la configuration de chaque connecteur. Les
étapes marquées facultatives ne s’appliquent qu’aux capacités déclarées. Les mêmes
instances de connecteurs sont conservées jusqu’à l’enregistrement des handlers.

```mermaid
flowchart TD
    start["yamcps serve"] --> discover["Découvrir les entry points yamcps.connectors sans importer les plugins"]
    discover --> select["Sélection explicite dans l’ordre fourni, sinon tous par ordre alphabétique"]
    select --> load["Charger les factories sélectionnées et valider les connecteurs"]
    load --> secrets["Résoudre les secrets depuis le coffre"]
    secrets --> configs["Résoudre les paramètres non secrets"]
    configs --> configure["Pour chaque connecteur : configure puis configure_configs, si présents"]
    configure --> skills["Facultatif : skill_roots et indexation des fichiers"]
    skills --> next{"Autre connecteur ?"}
    next -->|Oui| configure
    next -->|Non| peers["Facultatif : configure_peers avec les autres connecteurs chargés"]
    peers --> server["Construire StrictServer avec le catalogue de skills"]
    server --> register["Appeler register pour chaque connecteur, puis enregistrer les ressources des skills"]
    register --> transport["Lancer stdio ou HTTP local"]
```

Ce parcours décrit la commande CLI `serve` ; les sources de valeurs de l’API
Python sont détaillées dans les sections consacrées aux secrets et aux configurations.
Les champs obligatoires manquants sont demandés uniquement avec un terminal ; sinon,
le démarrage échoue avec une commande de préconfiguration. Toute erreur de plugin
interrompt ce parcours avant le lancement du transport.

## Écrire un connecteur

Convention : distribution `yamcps-github`, module `yamcps_github`, identifiant `github`. Le contrat
public `yamcps.Connector` est un `Protocol` structurel : aucun héritage requis.

```python
from mcp.server import MCPServer


class GitHubConnector:
    id = "github"
    api_version = 1

    def register(self, server: MCPServer) -> None:
        @server.tool()
        async def github_status() -> str:
            """Report connector status."""
            return "ready"
```

Dans le `pyproject.toml` du plugin :

```toml
[project]
name = "yamcps-github"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = ["yamcps>=0.5,<0.6"]

[project.entry-points."yamcps.connectors"]
github = "yamcps_github:GitHubConnector"
```

Cet exemple minimal cible yamcps 0.5. Le contrat des connecteurs est stable depuis 0.3 ; fixer la
borne basse sur la plus ancienne version testée (`>=0.4.0` pour les secrets conditionnels) et la
borne haute sur la prochaine version mineure, à relever après chaque nouvelle version mineure de
yamcps : une borne `<0.5` empêche d’installer le plugin avec yamcps 0.5.

La cible est une factory sans argument ; la classe ci-dessus convient directement. L’entry point
doit porter le même nom que `id`. `api_version` déclare la version du contrat implémentée (voir
[Version du contrat et compatibilité](#version-du-contrat-et-compatibilité)). Préfixer outils et prompts par `github_` et choisir des URI
propres au connecteur. Les doublons sont des erreurs. L’enregistrement est synchrone ; les handlers
peuvent être asynchrones. Les dépendances réseau doivent être créées et fermées dans les handlers ou
via les mécanismes de contexte du SDK ; ne pas effectuer d’appel réseau à l’import. Les paramètres
non secrets passent par `required_configs()` et `configure_configs()`. Les secrets passent par
`required_secrets()` et `configure()` ; la CLI les lit dans le coffre, sans repli sur les variables
d’environnement.

Installer le plugin avec pip : il est inclus par défaut par `yamcps serve`. Pour limiter les plugins
chargés, sélectionner leurs identifiants : `yamcps serve --connector github --connector demo`. La
découverte n’importe pas les plugins ; seules les factories sélectionnées sont chargées. Un échec de
chargement ou d’enregistrement interrompt le démarrage et identifie le plugin concerné. Les plugins
installés sont du code Python de confiance exécuté dans le processus.

Le package autonome [yamcps-demo](plugins/yamcps-demo) est un exemple complet avec Hatchling, entry
point et fichiers de skills inclus dans le wheel.

`yamcps new-plugin <id>` génère ce projet autonome dans `yamcps-<id>/` : `pyproject.toml` avec
entry point, dépendance `yamcps>=0.5.0,<0.6` et configuration Ruff et mypy strict, package
`yamcps_<id>` avec un connecteur minimal (outil `<id>_status`, `api_version` courant et mot-clé `yamcps-api-<n>`), skill `<id>-use`, tests
`unittest` basés sur `yamcps.testing` (contrat, appel en mémoire et en stdio), README conforme au
modèle de `yamcps-extras` et `.gitignore`. La commande refuse un dossier existant. Les gabarits
vivent dans `src/yamcps/templates/new_plugin` et sont rendus par `yamcps.scaffold` ;
`tests/test_new_plugin.py` génère un plugin, le valide avec Ruff et mypy strict, construit son
wheel, l’installe hors du projet et exécute ses tests. Relever `YAMCPS_REQUIREMENT` dans
`yamcps.scaffold` à chaque nouvelle version mineure, comme les bornes des plugins.

## Points d’extension des plugins (à partir de yamcps 0.6.0)

Trois mécanismes génériques permettent à un plugin d’étendre yamcps sans que le moteur
connaisse sa fonctionnalité. Ce sont des ajouts facultatifs : ils ne changent pas
`api_version`.

### Connecteurs pairs : `configure_peers(peers)`

Un connecteur qui orchestre d’autres plugins (routage, agrégation) déclare
`configure_peers(peers: Mapping[str, Connector]) -> None`, synchrone
(protocole `yamcps.PeerConsumer`). Le serveur l’appelle une fois, après la
configuration complète de tous les connecteurs (secrets, paramètres, skills) et avant
le premier `register()`. `peers` est un mapping en lecture seule des **autres**
connecteurs chargés, indexé par identifiant, dans l’ordre de chargement ; il ne
contient que les connecteurs sélectionnés.

Le connecteur découvre les capacités par duck typing et ne doit ni modifier un pair ni
appeler son `register()`. Chaque pair garde ses propres secrets et paramètres.

```python
from collections.abc import Mapping

from yamcps import Connector


class RouterConnector:
    id = "router"
    api_version = 1

    def configure_peers(self, peers: Mapping[str, Connector]) -> None:
        self._sources = {
            name: peer for name, peer in peers.items() if hasattr(peer, "router_sources")
        }
```

Une exception ou un hook asynchrone interrompt le démarrage avec une erreur
`Connector 'router' peers: …`, dont les valeurs secrètes sont masquées.

### Diagnostic : `doctor_checks()`

`doctor_checks() -> Iterable[yamcps.Check]`, synchrone (protocole
`yamcps.DiagnosticProvider`), ajoute des lignes au rapport de `yamcps doctor` :
modèle local absent, dossier de cache manquant, etc. Chaque `Check(status, subject,
detail, fix)` utilise `yamcps.Status` (`OK`, `WARNING`, `ERROR`) ; le moteur préfixe le
sujet par l’identifiant du connecteur (`my-api/cache`). Le hook est appelé après
`configure_peers()`, **sans** secrets ni paramètres injectés ; il ne doit ni appeler le
réseau ni afficher de secret. Une exception, un hook asynchrone ou un résultat qui n’est
pas un `Check` produit une ligne `ERROR` pour ce plugin sans masquer les autres.

```python
from collections.abc import Iterable
from pathlib import Path

from yamcps import Check, Status


class MyApiConnector:
    def doctor_checks(self) -> Iterable[Check]:
        cache = Path("~/.cache/my-api").expanduser()
        if cache.is_dir():
            yield Check(Status.OK, "cache", f"ready: {cache}")
        else:
            yield Check(Status.WARNING, "cache", "missing", f"mkdir -p {cache}")
```

### Commandes CLI : groupe d’entry points `yamcps.cli`

Un plugin publie une commande de premier niveau avec un entry point du groupe
`yamcps.cli`. Le nom de l’entry point est le nom de la commande (kebab-case) ; sa cible est
une fonction `register(parser: argparse.ArgumentParser) -> None`. yamcps crée le
sous-parseur, le passe à `register()`, qui ajoute options et sous-commandes puis
définit le handler avec `parser.set_defaults(handler=...)`. Le handler reçoit
l’`argparse.Namespace` et retourne `None` (code 0) ou un code de sortie entier. Lever
`yamcps.CommandError` pour une erreur attendue : le message est affiché sur stderr sans
trace, avec le code 2.

```toml
[project.entry-points."yamcps.cli"]
my-api = "yamcps_my_api.cli:register"
```

```python
import argparse

from yamcps import CommandError


def register(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--fail", action="store_true", help="Fail on purpose")
    parser.set_defaults(handler=_ping)


def _ping(args: argparse.Namespace) -> int | None:
    if args.fail:
        raise CommandError("ping failed")
    print("pong")
    return None
```

Règles :

- La découverte n’importe aucun plugin : `yamcps --help` affiche la description
  (`Summary`) de la distribution. Seul le plugin de la commande tapée est importé ; ne
  pas faire d’appel réseau à l’import.
- Une commande qui porte le nom d’une commande intégrée, un nom invalide ou un nom publié
  par plusieurs entry points est ignorée ; `yamcps doctor` la signale en `ERROR`.
- Un échec d’import, un `register()` qui lève une exception ou l’absence de handler
  produisent `yamcps: command '<nom>' from <distribution> …` et le code 2.
- L’aide et les messages restent en anglais, comme ceux de yamcps. Écrire les résultats
  sur stdout et les messages sur stderr.

## Tester un connecteur (`yamcps.testing`)

À partir de yamcps 0.5.0, le module `yamcps.testing` fournit les fixtures et vérifications
d’intégration que chaque dépôt de plugin réécrivait. Il ne dépend que de yamcps et du SDK MCP :
aucun extra n’est nécessaire. Ses assertions lèvent `AssertionError` et fonctionnent aussi bien
avec pytest qu’avec `unittest.TestCase` ou `unittest.IsolatedAsyncioTestCase`. Le plugin doit
être installé (par exemple `pip install -e .`) pour que son entry point soit découvert. Un plugin
qui l’utilise dans ses tests déclare `yamcps>=0.5` dans ses dépendances de développement.

| API | Rôle |
| --- | --- |
| `assert_plugin_contract(id, secrets=, configs=)` | Lance toutes les vérifications ci-dessous (asynchrone) |
| `assert_entry_point(id)` | Entry point présent, factory sans argument, `id` identique, `api_version` déclaré et pris en charge, hooks synchrones et appariés |
| `assert_api_version(connector)` | `api_version` déclaré explicitement et pris en charge par la version de yamcps installée |
| `assert_no_network_on_import(id)` | Import et factory exécutés dans un interpréteur neuf où sockets et DNS sont bloqués |
| `assert_skills(connector)` | Indexation des skills comme au démarrage : frontmatter, nom préfixé, refus des symlinks |
| `assert_prefixed_names(server, id)` | Outils et prompts préfixés par `<id>_` (`demo-secrets` → `demo_secrets_`) |
| `create_test_server(ids, secrets=, configs=, vault=)` | Serveur en mémoire, non interactif, sans lire l’environnement, `~/.config` ni le coffre réel |
| `connect(server)` | Client MCP en mémoire (`tool_names()`, `prompt_names()`, `call_tool()`, `read_text()`, `list_skills()`, `get_skill()`, SDK via `.mcp`) |
| `create_fake_vault(dossier, secrets)` | Vrai coffre chiffré avec une clé aléatoire, dans un dossier temporaire |
| `connector_secrets(id, valeurs)`, `connector_configs(id, valeurs)` | Vues injectées dans `configure()` et `configure_configs()`, pour les tests unitaires des hooks |
| `secret_values(...)`, `config_values(...)` | Mappings normalisés `YAMCPS_<ID>_<NOM>` |
| `run_cli(argv)` | Exécute `yamcps` dans le processus (commandes de plugin comprises) et retourne `CliResult(code, stdout, stderr)`, sans écrire le fichier de log de l’utilisateur |
| `collect_doctor_checks(*connecteurs)` | Appelle `configure_peers()` puis `doctor_checks()` comme `yamcps doctor`, sujets préfixés |

Les secrets et configurations sont groupés par connecteur puis par nom de champ, par exemple
`{"github": {"api-token": "faux-token"}}` ; `assert_plugin_contract` prend directement les champs du
connecteur testé. Exemple dans `tests/test_contract.py` d’un plugin :

```python
import tempfile
import unittest
from pathlib import Path

from yamcps.testing import assert_plugin_contract, connect, create_test_server


class GitHubContractTests(unittest.IsolatedAsyncioTestCase):
    async def test_contract(self) -> None:
        await assert_plugin_contract("github", secrets={"api-token": "faux-token"})

    async def test_status(self) -> None:
        server = create_test_server("github", secrets={"github": {"api-token": "faux-token"}})
        async with connect(server) as client:
            self.assertEqual(await client.call_tool("github_status"), {"result": "ready"})
```

Avec pytest, les mêmes appels s’écrivent dans des fonctions `async def` (pytest-asyncio). Les valeurs factices ne doivent jamais être de vrais identifiants. La vérification
réseau lance un sous-processus avec l’interpréteur courant ; `check_import=False` la désactive
lorsqu’un test l’exécute déjà séparément. `tests/test_demo_contracts.py` applique ce kit aux deux
plugins de démonstration.

## Configurations non secrètes des plugins

`yamcps.configs` fournit `ConfigSpec`, `ConnectorConfigs` et `ConfigStore`. Les paramètres sont des
chaînes stockées dans un fichier JSON en clair, séparé du coffre chiffré. Ne jamais y enregistrer de
token ou de mot de passe.

### Déclaration et injection

Déclarer les deux hooks synchrones suivants, en complément de `id` et `register()` :

```python
from yamcps import ConfigSpec, ConnectorConfigs


class ExampleConnector:
    id = "example"
    endpoint: str
    mode: str | None

    def required_configs(self) -> list[ConfigSpec]:
        """Describe the settings requested by the setup wizard.

        Returns:
            Configuration fields in prompt order.
        """
        return [
            ConfigSpec("endpoint", "Adresse du service sans identifiants"),
            ConfigSpec("mode", "Mode de fonctionnement", default="local"),
        ]

    def configure_configs(self, configs: ConnectorConfigs) -> None:
        """Load settings before registering handlers.

        Args:
            configs: Settings scoped to this connector.
        """
        self.endpoint = configs.require("endpoint")
        self.mode = configs.get("mode")

    # Implémenter également register(server) selon le contrat minimal.
```

Sans défaut (`default=None`), un champ exige une valeur non vide. Un défaut chaîne rend le champ
facultatif ; `default=""` permet de désactiver une option. Les noms suivent le kebab-case et sont
uniques par connecteur.

Les configurations sont injectées après `configure(secrets)`, avant les skills, `configure_peers()` et
l’enregistrement des handlers. Les connecteurs sans ces hooks restent utilisables ; sans
déclaration, aucun fichier de configuration n’est lu. L’API Python accepte
`create_server(config_values={...})` pour remplacer le fichier et l’environnement, ou un
`config_store` explicite ; ces options sont exclusives. Les vues par connecteur limitent la lecture
par nom sans constituer une sandbox : les plugins sont du code de confiance.

### Stockage et résolution

Le fichier par défaut est `~/.config/yamcps/config.json`, créé seulement lors d’une écriture.
`--config-file` permet de choisir un autre fichier pour les commandes `configs`, `secrets set` et
`serve`. Les clés sont normalisées par connecteur :

```json
{
  "YAMCPS_EXAMPLE_ENDPOINT": "https://api.example.com",
  "YAMCPS_EXAMPLE_MODE": "local"
}
```

La résolution applique la valeur enregistrée, puis la variable d’environnement si la clé est
absente, puis le défaut déclaré. Une chaîne vide enregistrée prévaut sur l’environnement. Supprimer
une valeur rétablit la résolution environnement/défaut sans supprimer les données ou fichiers
désignés par cette valeur.

Au démarrage, seuls les champs obligatoires manquants des connecteurs sélectionnés sont demandés, si
un terminal est disponible. Sans terminal, un diagnostic indique la commande de préconfiguration ;
le flux MCP n’est jamais lu comme une réponse. L’assistant explicite propose tous les champs
déclarés, même ceux ayant un défaut. Une saisie vide conserve la valeur existante ou le défaut. Le
lot n’est écrit qu’après la réussite de toutes les saisies.

Un verrou d’écriture et un remplacement atomique protègent le fichier. Les commandes de
configuration ne sont pas des outils MCP. Redémarrer le serveur après une modification : aucun
rechargement à chaud n’est prévu. Pour les clients MCP, utiliser le même compte local ou fournir
explicitement le même fichier de configuration, avec des chemins absolus pour ses valeurs de
chemins.

Voir les [commandes de configuration](README.md#configs) dans le README.

## Authentification des API

Le contrat minimal reste inchangé. Pour bénéficier de la découverte et de l’assistant, un connecteur
déclare `required_secrets() -> Iterable[SecretSpec]`. Chaque `SecretSpec(name, description="")`
décrit un champ obligatoire, sans valeur ni défaut. Les noms doivent être uniques dans le connecteur
et en kebab-case ; la liste peut être vide. Pour un token : `SecretSpec("token")` ; pour Basic Auth
: `SecretSpec("username")` et `SecretSpec("password")`.

Un connecteur peut ajouter la capacité `configure(secrets: ConnectorSecrets) -> None`, synchrone,
appelée avant l’indexation des skills et `register`. Elle valide et conserve ses identifiants ;
aucune donnée d’authentification n’est ajoutée aux schémas des outils MCP.

```python
from yamcps import ConnectorSecrets, SecretSpec, TokenAuth
from mcp.server import MCPServer


class GitHubConnector:
    id = "github"
    auth: TokenAuth

    def required_secrets(self) -> list[SecretSpec]:
        """Describe the credentials requested by the setup wizard.

        Returns:
            Required API credential fields in prompt order.
        """
        return [SecretSpec("token", "GitHub API token")]

    def configure(self, secrets: ConnectorSecrets) -> None:
        """Load API credentials before registering handlers.

        Args:
            secrets: Credentials scoped to the github connector.
        """
        self.auth = secrets.token_auth()  # secret nommé token

    def register(self, server: MCPServer) -> None:
        """Register handlers that use credentials internally.

        Args:
            server: MCP server receiving this connector's handlers.
        """
        # Dans le handler qui effectue la requête HTTPS :
        # headers = {"Authorization": self.auth.authorization_header().get_secret_value()}
        # Transmettre headers au client HTTP ; ne jamais les retourner ni les logger.
```

Pour Basic Auth : `self.auth = secrets.basic_auth()` lit `username` et `password` et fournit
également `authorization_header()`. Le nom d’utilisateur ne peut pas contenir `:` ; les identifiants
sont encodés en UTF-8 avant base64. Vérifier la compatibilité d’encodage avec l’API cible.
`token_auth(name="api-token", scheme="Token")` permet un autre nom de secret ou schéma.
`require(name)` et `get(name)` donnent un `SecretStr` pour les autres formats d’API. Les tokens
doivent être non vides et composés de caractères ASCII visibles ; les noms de secrets sont en
kebab-case. Les erreurs de configuration de plugins sont limitées et leurs valeurs connues sont
masquées dans les diagnostics du démarrage. Les auteurs doivent aussi éviter de propager les
credentials ou les en-têtes dans les erreurs de leurs handlers.

`yamcps.secrets` contient les objets masqués et les vues par connecteur ; `yamcps.vault` gère le
stockage chiffré ; `yamcps.onboarding` découvre les champs, pose les questions et collecte un lot
avant son écriture atomique. La CLI choisit les chemins par défaut ou explicites et autorise
l’interaction seulement si stdin est un terminal. Les valeurs absentes déclenchent un message
d’action sans lecture de stdin en mode non interactif. Les valeurs existantes ne sont pas
redemandées au démarrage ; l’assistant explicite permet de les remplacer ou de les conserver. Les
instances des plugins sélectionnés ne sont chargées qu’une fois : la déclaration, la résolution,
`configure` et `register` utilisent les mêmes instances. Un ancien plugin sans déclaration reste
utilisable, mais ses champs doivent être préconfigurés avec `set --name` si son `configure` les
exige. Les commandes de gestion ne sont pas des outils MCP accessibles à un modèle. Un coffre
explicitement sélectionné remplace la source environnement pour l’injection. `os.environ` n’est pas
modifié. Les plugins restent du code de confiance : la vue par connecteur est une convention d’API,
pas une sandbox.

Le format binaire est `HMCPVAULT` (signature historique conservée) + version `0x01` + nonce 12
octets + ciphertext avec tag GCM 16 octets. L’en-tête est authentifié comme données associées. Le
contenu chiffré est un objet JSON de noms normalisés vers des valeurs texte. La clé de 32 octets est
produite par `AESGCM.generate_key` ; les nonces sont produits par le générateur système via
`os.urandom`. Chaque sauvegarde génère un nouveau nonce. Le coffre vise un usage local à faible
volume ; pas de service multi-utilisateur, de verrou distribué ni de stockage de clé dans le
trousseau.

Voir le [manuel utilisateur](README.md#secrets) pour les limites de protection, les sauvegardes et
la portée des références ANSSI.

### Secrets conditionnels (à partir de yamcps 0.4.0)

Le hook public facultatif synchrone `required_secrets_for_configs(configs: ConnectorConfigs) ->
Iterable[SecretSpec]` sélectionne les secrets requis à partir de la configuration résolue, sans
dépendre d’un appel préalable à `configure_configs`. `required_secrets()` reste le catalogue complet
: le résultat conditionnel contient exclusivement des `SecretSpec` de ce catalogue, identifiés par
nom, sans doublon. Les descriptions du catalogue sont utilisées pour les saisies. Sans ce hook, tous
les secrets du catalogue restent requis. Les déclarations invalides et les hooks asynchrones
provoquent un `ConnectorError` sans exposer leur diagnostic brut.

L’[ordre de démarrage](#organisation-et-démarrage) distingue la résolution des configurations de
leur injection. Le hook reçoit les valeurs résolues depuis le fichier, l’environnement et les
défauts, ou depuis `config_values` explicite. Toutes les sélections sont évaluées avant la première
demande de secret. Le hook valide lui-même la sélection métier ; le moteur ne connaît aucun service
ARR. Il ne doit faire aucun appel réseau.

Exemple à intégrer à un connecteur unique `arr` (implémenter aussi `register(server)` et
éventuellement `skill_roots()`) :

```python
from yamcps import ConfigSpec, ConnectorConfigs, ConnectorSecrets, SecretSpec


class ArrConnector:
    id = "arr"

    def required_configs(self) -> list[ConfigSpec]:
        """Declare the mandatory explicit service selection."""
        return [ConfigSpec("enabled-services", "Services activés, par exemple sonarr,seerr")]

    def required_secrets(self) -> list[SecretSpec]:
        """Return the complete credential catalogue."""
        return [
            SecretSpec(f"{service}-api-key")
            for service in ("sonarr", "radarr", "prowlarr", "seerr")
        ]

    def selected_services(self, configs: ConnectorConfigs) -> list[str]:
        """Validate the explicit service selection.

        Args:
            configs: Resolved plaintext settings.

        Returns:
            Selected service identifiers.

        Raises:
            ValueError: The selection is empty, duplicated or contains unknown names.
        """
        services = [name.strip() for name in configs.require("enabled-services").split(",")]
        allowed = {"sonarr", "radarr", "prowlarr", "seerr"}
        if (
            not services
            or any(name not in allowed for name in services)
            or len(set(services)) != len(services)
        ):
            raise ValueError("Invalid enabled-services selection")
        return services

    def required_secrets_for_configs(self, configs: ConnectorConfigs) -> list[SecretSpec]:
        """Select credentials before settings are injected.

        Args:
            configs: Resolved connector configuration.

        Returns:
            Only credentials for the selected services.
        """
        return [SecretSpec(f"{name}-api-key") for name in self.selected_services(configs)]

    def configure(self, secrets: ConnectorSecrets) -> None:
        """Retain credentials until the selected services are configured.

        Args:
            secrets: Connector-scoped credentials.
        """
        self.secrets = secrets

    def configure_configs(self, configs: ConnectorConfigs) -> None:
        """Configure only selected services before tools and skills are registered.

        Args:
            configs: Resolved connector settings.
        """
        self.services = self.selected_services(configs)
        self.api_keys = {name: self.secrets.require(f"{name}-api-key") for name in self.services}
```

Le plugin expose ensuite uniquement les outils et racines de skills de `self.services`, sous sa
responsabilité. Le moteur ne filtre pas les outils ou les skills. Ne jamais retourner ni logger
`api_keys`.

`yamcps configs set` reste indépendant des secrets. `yamcps secrets set --connector arr
--config-file /chemin/config.json` résout la sélection avant de proposer les secrets actifs ;
`--name` refuse un secret inactif ou absent du catalogue conditionnel. Sans terminal et sans
sélection requise, la commande échoue en indiquant `yamcps configs set --connector arr`, sans lire
stdin ni demander tous les secrets. Désactiver un service ne supprime aucune valeur du coffre ; sa
réactivation réutilise les secrets existants au démarrage. L’assistant explicite permet toujours de
les conserver ou de les remplacer.

Redémarrer après modification : aucun changement dynamique à chaud. Un plugin utilisant ce hook doit
déclarer au minimum `yamcps>=0.4.0` (par exemple `yamcps>=0.4.0,<0.6`) ; ce contrat n’est pas
disponible dans yamcps 0.3.0.

### Sources de secrets dans l’API Python

La CLI utilise toujours le coffre, sans repli sur l’environnement ni chargement implicite de `.env`.
`create_server(..., secret_values=...)` accepte une source explicite. Sans coffre ni source
explicite, l’API Python conserve la lecture des variables `YAMCPS_<CONNECTEUR>_<SECRET>` pour
compatibilité.

### Sécurité et exploitation du coffre

Le chiffrement authentifié AES-256-GCM utilise un nonce aléatoire de 96 bits à chaque écriture et un
tag de 128 bits. Une mauvaise clé ou une altération provoque un refus de lecture. Ces choix
s’appuient sur les principes des [guides cryptographiques
ANSSI](https://cyber.gouv.fr/reglementation/reglementation-identite-confiance-numerique/securite-echanges-voie-electronique/referentiel-general-de-securite/documents-referentiel-general-de-securite/)
et l’implémentation [AESGCM de
cryptography](https://cryptography.io/en/latest/hazmat/primitives/aead/). **yamcps n’est pas un
produit qualifié ou certifié ANSSI et cette implémentation n’a pas fait l’objet d’un audit de
conformité.**

Conserver et sauvegarder la clé séparément du coffre, avec des accès restreints. La perte de la clé
rend les secrets irrécupérables. La possession du coffre et de la clé permet leur déchiffrement ; le
chiffrement au repos ne protège pas contre un processus ou un plugin compromis ayant les mêmes
droits. Les secrets sont déchiffrés en mémoire et Python ne garantit pas leur effacement sécurisé.
Basic Auth encode les identifiants en base64 : les appels API doivent utiliser HTTPS avec validation
des certificats, comme les appels avec token.

Les écritures sont atomiques et protégées par un fichier `.lock` ; elles ne permettent pas de
détecter la restauration d’une ancienne version valide du coffre. Après un arrêt brutal pendant une
modification, vérifier qu’aucune commande d’écriture n’est active avant de retirer un verrou
résiduel. Conserver une sauvegarde protégée ; la rotation de clé n’est pas automatisée dans cette
version (créer un nouveau coffre et y réenregistrer les identifiants). Les fichiers `*.yamcps-key`,
`*.yamcps-vault` et leurs verrous sont ignorés par Git. Ne jamais placer de secrets dans les
dossiers de skills, qui sont publiés via MCP.

## Skills

Implémenter facultativement `skill_roots() -> Iterable[Path]`. Chaque chemin désigne **un dossier de
skill**, contenant `SKILL.md` et ses fichiers annexes :

```python
def skill_roots(self):
    return [Path(__file__).parent / "skills" / "github-review"]
```

Le nom du dossier et le champ YAML `name` doivent être identiques, en minuscules avec tirets,
préfixés par l’identifiant du connecteur (`github-review`). Une `description` non vide est
obligatoire. Les symlinks sont refusés. Inclure les fichiers de skills dans les distributions et ne
pas y placer de secrets : tous les fichiers sous ces dossiers sont publiés.

Les fichiers sont indexés et mémorisés au démarrage : aucune lecture arbitraire de chemin
utilisateur, aucun rechargement à chaud, aucune exécution de script. Les URI sont de la forme
`skill://github-review/SKILL.md`. Les fichiers texte et binaires sont disponibles par les ressources
MCP standard ; `skills/list` et `skills/get` exposent les métadonnées et le manifeste SHA-256 avec
tailles en octets.

**Compatibilité SDK :** le SDK PyPI `mcp==2.3.0` testé fournit `Extension`, mais pas le module
`mcp.server.skills` décrit par sa documentation. `yamcps.skills` isole donc un adaptateur utilisant
cette API publique pour l’extension `io.modelcontextprotocol/skills`. La lecture reste possible avec
les ressources standard sur les clients ne prenant pas en charge cette extension. Le serveur
n’installe pas les skills dans les agents ; leur chargement dépend du client.

## Distribution et compatibilité

Hatchling produit wheel et sdist. Les fichiers de skills doivent être inclus dans le package du
plugin et accessibles depuis son installation, sans dépendre du répertoire courant. Le wheel
`yamcps-demo` valide cette organisation.

L’adaptateur Skills est isolé pour permettre son
remplacement par une API native du SDK après validation de compatibilité.

Pour les changements de protocole, de contrat ou de packaging, vérifier les intégrations en mémoire,
stdio et HTTP local ainsi que l’installation des wheels hors du dépôt. Les tests couvrent notamment
découverte sans import, doublons, contrats invalides, empreintes et refus des symlinks.

### Version du contrat et compatibilité

Deux informations distinctes décrivent la compatibilité d’un plugin :

- **`api_version`**, attribut entier de la classe du connecteur, est la version du *contrat de
  chargement* qu’il implémente : factory, `id`, `register()` et hooks facultatifs avec leurs
  signatures et leur ordre d’appel. Le moteur la vérifie au chargement.
- **La plage `yamcps>=…,<…`** du `pyproject.toml` couvre le reste de l’API Python utilisée
  (`yamcps.testing`, `Check`, `SecretSpec`…) et reste nécessaire pour pip.

yamcps expose `yamcps.PLUGIN_API_VERSION` (version courante, actuellement `1`) et
`yamcps.SUPPORTED_PLUGIN_API_VERSIONS` (versions chargeables, actuellement `(1,)`). Au chargement :

| Déclaration du plugin | Comportement |
| --- | --- |
| `api_version` dans les versions prises en charge | Chargé normalement |
| Absente (plugins antérieurs à yamcps 0.5.0) | Chargé comme version 1, avec un avertissement dans les logs |
| Supérieure à la plus récente prise en charge | Erreur : mettre à jour yamcps |
| Inférieure à la plus ancienne prise en charge | Erreur : mettre à jour le plugin |
| Pas un entier strictement positif | Erreur de contrat |

`yamcps.testing.assert_entry_point()` (et donc `assert_plugin_contract()`) exige une déclaration
explicite : les nouveaux plugins et ceux qui adoptent le kit déclarent `api_version = 1`.
L’attribut est ignoré par les versions de yamcps antérieures à 0.5.0 : un plugin peut le
déclarer sans relever sa borne basse.

Règles d’évolution du contrat :

- Ajouter un hook **facultatif**, un champ optionnel ou une capacité détectée par `hasattr` ne
  change pas `api_version`.
- Supprimer ou rendre obligatoire un hook, changer une signature, l’ordre d’appel ou la sémantique
  d’un hook existant incrémente `PLUGIN_API_VERSION`.
- Lors d’un incrément, la version précédente reste dans `SUPPORTED_PLUGIN_API_VERSIONS` pendant au
  moins une version mineure de yamcps (une version majeure après 1.0), le temps de migrer les
  plugins ; son retrait est annoncé dans les notes de version.
- La tolérance envers les plugins sans `api_version` pourra être retirée à la même occasion, avec
  préavis dans les notes de version.
- Exception décidée pour 0.6.0 : les hooks `rag_config()`/`configure_rag()` sont retirés sans
  incrémenter `api_version`, car ils ne concernaient que les plugins RAG et que les incrémenter
  aurait rendu inchargeables tous les autres plugins. Un connecteur qui les déclare encore est
  refusé au chargement avec un message vers `yamcps-core-rag` (`yamcps.connectors.REMOVED_HOOKS`).

Après 1.0, un plugin qui déclare une version prise en charge peut donc borner yamcps à la majeure
(`yamcps>=1.2,<2`) au lieu de la mineure suivante. Avant 1.0, garder la borne haute sur la mineure
suivante comme décrit plus haut.

### Recherche et installation des plugins publiés

`yamcps connectors search` ne s’appuie sur aucun index maintenu à la main : il interroge les
dépôts de paquets déjà configurés pour pip, ceux depuis lesquels `pip install` installerait le
plugin. `src/yamcps/plugin_search.py` :

1. lit la configuration avec `python -m pip config list` (fichiers `pip.conf`/`pip.ini` et
   variables `PIP_*`, avec la même priorité que pip : environnement, section `[install]`, puis
   `[global]`) : `index-url`, chaque `extra-index-url` et `cert`. Sans pip, seules
   `PIP_INDEX_URL`, `PIP_EXTRA_INDEX_URL` et `PIP_CERT` sont lues ; sans configuration, PyPI ;
2. liste les projets `yamcps-*` de chaque index via l’API Simple (JSON PEP 691, ou HTML PEP 503
   pour les dépôts internes plus anciens) ;
3. lit les métadonnées du dernier wheel final non retiré (fichier `.metadata`, PEP 658/714) :
   `Summary`, `Keywords`, `Project-URL` et la plage de yamcps de `Requires-Dist`.

Un projet présent sur plusieurs index est décrit depuis le premier, dans l’ordre de pip. Les
identifiants d’un index (`https://user:token@hôte/simple`, ou `~/.netrc`) ne sont envoyés qu’à
l’hôte de cet index et ne sont jamais affichés ; `cert` remplace le magasin de certificats pour
les dépôts internes. Les index doivent être en https.

`yamcps connectors install` et `uninstall` (`src/yamcps/plugin_manager.py`) appellent
`python -m pip` avec l’interpréteur courant, donc avec la même configuration. Seuls des noms de
package (`arr`, `yamcps-arr`) suivis d’une plage facultative sont acceptés : chemins, URL et
options pip sont refusés. Pendant l’installation, un fichier de contraintes temporaire fixe
`yamcps==<version en cours>` : un plugin dont les bornes excluent cette version échoue (ou pip
retient une version plus ancienne du plugin) au lieu de remplacer le serveur. C’est une raison
de plus pour publier des bornes précises.

Pour qu’un plugin soit trouvé avec toutes ses informations :

- publier un wheel nommé `yamcps-<id>` (PyPI ou dépôt interne exposant les métadonnées séparées,
  ce que font PyPI, devpi, Artifactory, Nexus et GitLab récents) ;
- déclarer `yamcps` dans `dependencies`, avec sa plage de versions ;
- ajouter le mot-clé `yamcps-api-<n>` (par exemple `keywords = ["yamcps", "yamcps-api-1"]`) :
  `connectors list` l’affiche sans importer le plugin et `search` s’en sert pour signaler un
  contrat non pris en charge (`API <n> unsupported`) avant installation. Il doit correspondre à l’attribut `api_version` de la classe ; `yamcps new-plugin` génère les deux.

Le statut affiché vaut `installed`, `compatible`, `yamcps mismatch` (version de yamcps hors de
la plage du plugin), `API <n> unsupported` ou `unknown` (métadonnées absentes, plage non
numérique comme `==0.5.*`, ou version de yamcps non numérique). La liste complète de PyPI pèse
plusieurs dizaines de Mo : la commande prend quelques secondes et n’est jamais appelée au
démarrage ni à l’import. Les tests (`tests/test_plugin_search.py`) remplacent l’ouverture d’URL
et l’appel à pip, et n’accèdent jamais au réseau.

## Recherche documentaire et RAG (plugin `yamcps-core-rag`)

Depuis yamcps 0.6.0, le moteur ne contient plus aucun code RAG : `yamcps.rag`, les hooks
`rag_config()`/`configure_rag()`, la commande `yamcps models download`, l’extra `rag`, le
diagnostic des modèles et le plugin `yamcps-demo-rag` ont été retirés. La recherche
documentaire est fournie par le plugin
[yamcps-core-rag](https://github.com/JoReci2/yamcps-core-rag), chargé comme n’importe quel
connecteur. Il s’appuie uniquement sur les points d’extension génériques du moteur :

| Besoin | Point d’extension utilisé par `yamcps-core-rag` |
| --- | --- |
| Découvrir les sources RAG des autres plugins | `configure_peers(peers)` |
| Exposer la recherche aux clients MCP | `register(server)`, comme tout connecteur |
| Télécharger un modèle local | Commande `yamcps rag …` via l’entry point `yamcps.cli` |
| Vérifier les modèles déclarés | `doctor_checks()` |

### Migrer un plugin RAG

1. Ajouter la dépendance `yamcps-core-rag` et remplacer les imports `yamcps.rag` par ceux du
   package `yamcps_core_rag` (contrat `RetrievalIndex`, `Index`, `Document`…), selon sa
   documentation.
2. Supprimer `rag_config()` et `configure_rag()` : yamcps 0.6 refuse un connecteur qui les
   déclare encore, avec un message explicite au chargement.
3. Déclarer la source selon le contrat de `yamcps-core-rag`, que le plugin découvre via
   `configure_peers()`. Les secrets et paramètres de la source restent ceux de son propre
   connecteur.
4. Remplacer `yamcps[rag]` par l’extra correspondant de `yamcps-core-rag`, et
   `yamcps models download` par sa commande CLI.
5. Relever la borne `yamcps>=0.6,<0.7` et retirer `rag_dir=` des appels à
   `create_test_server()`/`assert_plugin_contract()`.

Le format SQLite des index existants est repris par `yamcps-core-rag` ; consulter son guide de
migration pour l’emplacement des bases (`YAMCPS_RAG_DIR`) et des modèles (`YAMCPS_MODELS_DIR`).

## Essayer le plugin de démonstration des secrets

Depuis la racine du dépôt :

```sh
python -m pip install -e . -e plugins/yamcps-demo-secrets
yamcps serve --connector demo-secrets
```

Le premier lancement demande un token, un nom d’utilisateur et un mot de passe. Utiliser des valeurs
fictives : ce plugin ne contacte aucune API. Après connexion avec un client MCP, appeler
`demo_secrets_status` sans argument pour vérifier le chargement et la construction locale des
authentifications Bearer et Basic. L’outil retourne uniquement le statut et les schémas, jamais les
valeurs.

```sh
yamcps secrets set --connector demo-secrets
yamcps secrets delete --connector demo-secrets --name token
yamcps serve --connector demo-secrets
```

La première commande ouvre l’assistant complet ; après la suppression du token, le prochain
lancement ne demande que ce champ. Le skill `skill://demo-secrets-check/SKILL.md` décrit l’outil.
Pour un client sans terminal, exécuter d’abord la commande `secrets set` dans un terminal. Voir le
[README du plugin](plugins/yamcps-demo-secrets/README.md).

## Logs du moteur et des connecteurs

La CLI configure un handler Python sur stderr et un `RotatingFileHandler` UTF-8
(date, niveau, nom du logger). Le fichier obligatoire est
`~/.config/yamcps/yamcps.log`, avec rotation à 1000000 octets et cinq archives.
`--log-path`, `--log-rotation` et `--log-level` sont disponibles avant la commande
ou après `serve`. Un niveau explicite prévaut sur `--debug`. Une erreur
d’ouverture interrompt la commande avant le chargement des plugins, sans traceback.
`yamcps serve --debug` active DEBUG dans la hiérarchie `yamcps` ; les bibliothèques
tierces conservent leur niveau habituel pour éviter leurs traces de payloads HTTP/MCP.
Sans cette option, le niveau est INFO. L’API Python ne configure aucun handler :
l’application hôte reste responsable du logging. Aucun hook de plugin supplémentaire
n’est requis ; les connecteurs existants restent compatibles. Pour participer :

```python
import logging

logger = logging.getLogger("yamcps.connectors.my-api")
logger.debug("Starting synchronization")
logger.info("Synchronization completed")
```

Ne pas installer de handler, modifier le niveau ou désactiver la propagation dans
un connecteur. Réserver DEBUG aux étapes de diagnostic et INFO aux événements
utiles en exploitation ; WARNING/ERROR signalent les anomalies. Le plugin demo
illustre une trace pendant un appel d’outil. Les logs ne sont pas des notifications
MCP envoyées au client.

Ne jamais journaliser les secrets, valeurs de configuration, arguments/résultats
d’outils, corps HTTP, en-têtes d’authentification ou exceptions brutes susceptibles
de les contenir, même en DEBUG. Le moteur ne journalise que ses étapes et les
identifiants des connecteurs ; il ne peut pas assainir les messages arbitraires
des plugins, qui restent du code de confiance.

## Présentation CLI et édition interactive

`terminal.py` centralise la présentation Rich : détection du terminal, respect de
`NO_COLOR`, cellules traitées comme du texte littéral (pas de markup interprété).
Les invites vont sur stderr, avec les saisies de secrets toujours assurées par
`getpass`. Les listes vont sur stdout uniquement pour leurs commandes explicites ;
aucune interface plein écran ne s’ouvre lors de `serve`. `connectors list` découvre
les entry points sans importer les plugins. `configs list` charge les déclarations
`ConfigSpec` des plugins sélectionnés pour afficher description, défaut et valeur
stockée, sans appeler leurs hooks de configuration ni collecter leurs secrets.
Les champs inconnus sont conservés et listés dans la vue globale.

`editor.py` utilise prompt-toolkit et le lexer JSON de Pygments pour une application
plein écran portable. Rich, prompt-toolkit et Pygments sont des dépendances directes
car ils fournissent respectivement les tableaux, l’édition clavier et la coloration.
L’extra dev ajoute les stubs de Pygments pour mypy strict. Les références sont la
[documentation prompt-toolkit](https://python-prompt-toolkit.readthedocs.io/en/stable/pages/full_screen_apps.html)
et le [lexer JSON de Pygments](https://pygments.org/docs/lexers/#pygments.lexers.data.JsonLexer).

Le buffer de l’éditeur reste en mémoire, sans éditeur externe ni fichier temporaire
plaintext pour les secrets, sans historique persistant. `SecretMask` masque le texte
des valeurs, y compris les lignes JSON incomplètes, avant rendu et préserve les
positions du curseur. Le stockage contient les vraies valeurs, jamais les caractères
de masquage. Le mode plein écran utilise le buffer alternatif et l’efface à la
sortie. Les messages d’erreur JSON donnent uniquement ligne/colonne ou diagnostic
générique, jamais le contenu saisi. `Ctrl+S` valide un objet de chaînes sans clés
dupliquées ; `Ctrl+Q`/`Ctrl+C` annulent. Les secrets vides sont refusés. Pour supprimer
une valeur, retirer sa clé. L’éditeur n’est pas un export plaintext du coffre.

La portée d’un `--connector` correspond à l’ensemble exact des clés calculées depuis
ses déclarations, pas à un simple préfixe qui pourrait inclure un autre connecteur
au nom voisin. Les anciennes clés non déclarées et les autres connecteurs sont
préservés ; l’édition globale permet de les gérer sans importer les plugins. Les
configurations manquantes ont leur défaut (ou une chaîne vide) dans le buffer ; les
secrets manquants sont à remplir ou retirer. Le catalogue complet `required_secrets`
est utilisé pour éditer le coffre, indépendamment des fonctionnalités actives ;
les règles conditionnelles du wizard et du démarrage restent inchangées.

Les méthodes `ConfigStore.update` et `Vault.update` acceptent désormais `remove`
(pour les suppressions groupées) et `expected` (snapshot original). La comparaison
au snapshot est effectuée sous le verrou d’écriture exclusif, avant toute mutation.
Le contrat existant reste compatible ; sans `expected`, les mises à jour continuent
à fusionner les valeurs comme auparavant. Les ajouts, modifications et suppressions
d’une session constituent une seule transaction avec remplacement atomique. Une
concurrence, une validation invalide ou une annulation ne réécrit pas le fichier
existant. Le coffre n’est initialisé qu’au premier enregistrement de secrets.

`tests/test_terminal_editor.py` couvre les tableaux et sorties redirigées, les
métadonnées et invites, les scopes exacts, la préservation des inconnus, le JSON,
le masquage, les conflits et échecs d’écriture. Il pilote aussi une vraie application
prompt-toolkit avec une entrée pipe pour vérifier les touches de sauvegarde et
annulation. Les tests MCP historiques restent exécutés pour vérifier le transport.
