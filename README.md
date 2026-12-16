# yamcps — Yet Another Model Context Protocole Server

**yamcps** est un serveur MCP Python extensible qui expose les fonctionnalités de
connecteurs à des assistants compatibles avec le Model Context Protocol.
Python 3.12 ou supérieur est requis.

```mermaid
flowchart LR
    assistant["Assistant compatible MCP"]
    subgraph yamcps [yamcps]
        server["Serveur MCP"]
        connectors["Connecteurs installés"]
        server <--> connectors
    end
    services["Services et API"]
    documents["Documents et données"]
    assistant <-->|stdio ou HTTP| server
    connectors <--> services
    connectors <--> documents
```

Vous installez les connecteurs adaptés à vos sources. yamcps expose leurs outils,
ressources et prompts à votre assistant via une interface MCP commune.

## Table des matières

- [Fonctionnalités](#fonctionnalités)
- [Quickstart](#quickstart)
- [Connecter un client MCP](#connecter-un-client-mcp)
- [Configuration et commandes](#configuration-et-commandes)
- [Consulter les skills](#consulter-les-skills)
- [Résoudre les erreurs courantes](#résoudre-les-erreurs-courantes)
- [Dépôts des plugins](#dépôts-des-plugins)
- [Développement](#développement)

## Fonctionnalités

- Connecteurs indépendants : outils, ressources et prompts MCP.
- Skills et fichiers associés accessibles via MCP.
- Configuration locale en JSON et coffre chiffré avec saisie interactive des secrets.
- RAG facultatif : indexation et recherche lexicale ou sémantique locale.
- Transports stdio et Streamable HTTP : loopback par défaut, authentification Bearer obligatoire,
  contrôle de l’en-tête `Origin` et écoute sur toutes les interfaces seulement avec `--allow-remote`.
- Diagnostic de l’installation (`yamcps doctor`), génération de la configuration des clients MCP
  (`yamcps client`) et rotation du token HTTP (`yamcps secrets rotate-token`).
- Génération d’un squelette de plugin prêt à tester (`yamcps new-plugin`).

## Quickstart

Python 3.12 ou supérieur et un client compatible MCP sont requis.
Créer un environnement virtuel, puis installer yamcps :

### Windows (PowerShell)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install yamcps
```

### Unix (Linux / macOS)

```sh
python3 -m venv .venv
.venv/bin/python -m pip install yamcps
```

Installer ensuite au moins un connecteur dans ce même environnement, par exemple
avec `yamcps connectors search` puis `yamcps connectors install <nom>`, ou selon les
instructions de son dépôt. Yamcps fournit le serveur ; les connecteurs fournissent
les outils et ressources utilisables par votre assistant.

Les commandes suivantes supposent un environnement activé. Sinon, remplacer
`yamcps` par `.\.venv\Scripts\yamcps.exe` sous Windows ou `.venv/bin/yamcps`
sous Unix, et `python` par l’exécutable Python du même environnement.

```sh
yamcps connectors list
# Si le connecteur demande des secrets ou des paramètres obligatoires :
yamcps secrets set --connector <identifiant>
yamcps configs set --connector <identifiant>
# Vérifier l’installation en une passe :
yamcps doctor
```

Remplacer `<identifiant>` par le nom affiché pour le connecteur installé.
Générer ensuite la configuration du client MCP, avec le chemin absolu de cet
environnement déjà renseigné :

```sh
yamcps client                   # Claude Desktop, Cursor… (mcpServers)
yamcps client --format vscode   # VS Code (.vscode/mcp.json)
```

Coller le JSON affiché dans le fichier de configuration du client, puis redémarrer
le client. Pour HTTP et les autres options, voir ci-dessous.

## Connecter un client MCP

### Stdio

Le client MCP lance lui-même le serveur. `yamcps client` affiche une
configuration prête à coller, avec le chemin absolu de l’exécutable `yamcps`
de l’environnement courant (ou, à défaut, de son Python suivi de `-m yamcps`).
Sous Windows, les barres obliques inverses sont déjà échappées pour JSON.
Exemple de sortie sous Unix :

```json
{
  "mcpServers": {
    "yamcps": {
      "command": "/chemin/absolu/vers/.venv/bin/yamcps",
      "args": [
        "serve"
      ]
    }
  }
}
```

Les options `--connector`, `--config-file`, `--vault` et `--key-file` sont
reportées dans `args`, avec des chemins absolus. Utiliser `--format vscode` pour
le format `servers` de VS Code et `--name` pour changer le nom du serveur.

Stdio est le transport par défaut. Les logs sont envoyés sur stderr ; stdout
est réservé au protocole MCP. Configurer les secrets et paramètres obligatoires
dans un terminal avant de lancer le client : voir la [configuration](#configuration-et-commandes).

### HTTP (Streamable HTTP)

L’authentification Bearer est obligatoire pour HTTP, y compris sur loopback.
Générer d’abord un token aléatoire dans le coffre chiffré :

```sh
yamcps secrets rotate-token
```

Le token est affiché **une seule fois** sur stdout : le copier aussitôt dans le
client MCP. Il n’est jamais écrit dans les logs. Pour choisir soi-même la valeur,
utiliser plutôt la saisie masquée :

```sh
yamcps secrets set --connector yamcps-server --name bearer-token
```

Utiliser alors un token ASCII sans espaces (lettres, chiffres,
`-`, `.`, `_`, `~`, `+`, `/`, avec éventuellement des `=` à la fin).
Le token n’est jamais un argument CLI ni un paramètre JSON. Le nom
`yamcps-server` est réservé aux secrets du serveur, sans plugin à installer.

Générer la configuration du client et la commande de démarrage du serveur :

```sh
yamcps client --transport http --port 8000
yamcps client --transport http --format vscode
```

Le JSON est affiché sur stdout ; la commande de démarrage, l’emplacement du coffre
et la marche à suivre pour le token sur stderr. Le token n’est jamais lu ni affiché :
au format `mcpServers`, remplacer `<token>` dans l’en-tête `Authorization` ; au
format `vscode`, VS Code le demande dans une saisie masquée. `--ip` doit être
l’adresse que le client joint (`0.0.0.0` et `::` sont refusés) ; hors loopback,
un avertissement rappelle de placer HTTPS devant le serveur.

Démarrer ensuite le serveur dans un terminal et le laisser ouvert.

#### Windows (PowerShell)

```powershell
.\.venv\Scripts\yamcps.exe serve --transport http --port 8000
```

#### Unix

```sh
.venv/bin/yamcps serve --transport http --port 8000
```

Dans le client MCP, choisir Streamable HTTP et renseigner
`http://127.0.0.1:8000/mcp`. Adapter le port si nécessaire et arrêter le serveur
avec `Ctrl+C`. Renseigner le token dans les paramètres Bearer du client
ou dans l’en-tête `Authorization: Bearer <token>`. Sans token valide, les requêtes
sont refusées (HTTP 401). Le serveur HTTP ne démarre pas sans token configuré.
Stdio ne nécessite pas de token.

Pour changer de token, lancer `yamcps secrets rotate-token`, redémarrer le serveur
et mettre à jour les clients : l’ancien token est refusé après le redémarrage.
Au démarrage HTTP, un avertissement est écrit sur stderr si le token compte moins
de 32 caractères (ou moins de 10 caractères distincts), si sa date de création est
inconnue (token saisi avec `secrets set` ou l’éditeur) ou s’il est plus ancien que
`--token-max-age` jours (90 par défaut, `0` désactive le contrôle d’âge). Le serveur
démarre quand même ; aucune valeur n’apparaît dans ces messages. Avec un coffre personnalisé, utiliser les mêmes options
`--vault` et `--key-file` pour la configuration et le démarrage.

HTTP écoute sur `127.0.0.1` par défaut. Pour choisir une autre adresse IPv4 ou IPv6 :

```sh
yamcps serve --transport http --ip 192.168.1.10 --port 8000
```

Dans le client, utiliser l’adresse joignable du serveur, par exemple
`http://192.168.1.10:8000/mcp` ou `http://[::1]:8000/mcp` en IPv6. Les noms DNS
ne sont pas acceptés par `--ip`. Hors loopback, un avertissement rappelle au
démarrage que le token circule en clair sans HTTPS.

Écouter sur toutes les interfaces (`0.0.0.0` en IPv4, `::` en IPv6) exige le
drapeau explicite `--allow-remote` ; sans lui, le serveur refuse de démarrer :

```sh
yamcps serve --transport http --ip 0.0.0.0 --allow-remote
```

#### En-tête `Origin` (protection DNS rebinding)

Une requête HTTP qui porte un en-tête `Origin` (envoyé par les navigateurs) est
refusée avec HTTP 403 si cette origine n’est pas autorisée, quelle que soit
l’adresse d’écoute. Les origines loopback (`http://localhost`, `http://127.0.0.1`,
`http://[::1]`, en HTTP ou HTTPS et sur tout port) sont toujours acceptées. Les
clients MCP de bureau (Claude Desktop, VS Code, Cursor…) n’envoient pas d’`Origin`
et ne sont pas concernés. Pour autoriser une application web, répéter
`--allowed-origin` :

```sh
yamcps serve --transport http --allowed-origin https://app.example.com
```

La valeur est une origine `schéma://hôte[:port]`, sans chemin ni joker. yamcps ne
répond pas aux requêtes CORS de prévalidation : une application web d’une autre
origine passe en pratique par un reverse proxy qui les gère.

Le token donne accès à tous les connecteurs chargés, sans distinction d’utilisateur
ni expiration automatique. Pour un accès réseau, utiliser HTTPS via un reverse
proxy ou un tunnel chiffré : le token ne chiffre pas les échanges.

## Configuration et commandes

Les exemples avec `my-api` supposent un connecteur installé sous cet identifiant.
Afficher l’aide, en anglais et avec des exemples, avec `yamcps --help` ou
`yamcps <commande> --help`, et la version installée avec `yamcps --version`.

Dans un terminal, les listes sont présentées en tableaux colorés ; les assistants
`configs set` et `secrets set` affichent le nom du champ et sa description avant
la saisie. La configuration affiche aussi le défaut déclaré et la valeur actuelle
(ou le défaut utilisé à la saisie). Les secrets restent masqués. Définir `NO_COLOR=1`
pour désactiver les couleurs. Les sorties redirigées ne contiennent pas de codes
couleur : `connectors list` garde une ligne par connecteur (nom, entry point,
version de l’API et versions de yamcps compatibles séparés par une tabulation) et `secrets list` conserve un nom par ligne.

Un plugin peut ajouter ses propres commandes de premier niveau, par exemple
`yamcps rag …` : elles apparaissent dans `yamcps --help` avec la description du
package. Seul le plugin de la commande tapée est importé. Une commande de plugin qui
porte le nom d’une commande intégrée, ou que deux plugins publient, est ignorée et
signalée par `yamcps doctor`.

### `client`

```sh
yamcps client
yamcps client --format vscode --connector my-api
yamcps client --transport http --ip 127.0.0.1 --port 8000
```

| Option | Rôle |
| --- | --- |
| `--transport` | `stdio` (par défaut) ou `http` |
| `--format` | `mcpServers` (par défaut : Claude Desktop, Cursor…) ou `vscode` |
| `--name` | Nom du serveur dans le client (`yamcps` par défaut) |
| `--connector` | Connecteur à charger, reporté dans la commande ; option répétable |
| `--ip` et `--port` | Adresse et port HTTP joints par le client (`127.0.0.1:8000` par défaut) |
| `--config-file` | Fichier JSON des paramètres, reporté en chemin absolu |
| `--vault` et `--key-file` | Coffre et clé, reportés ensemble en chemins absolus |

La commande ne lit ni le coffre ni la configuration et ne démarre pas le serveur.
Relancer `client` après avoir déplacé ou recréé l’environnement virtuel.

### `connectors`

```sh
yamcps connectors list
yamcps connectors search
yamcps connectors search media
yamcps connectors install arr
yamcps connectors install 'arr>=0.3' --upgrade
yamcps connectors uninstall arr
```

`list` affiche les connecteurs installés, leur entry point, la version de l’API
du contrat qu’ils déclarent (mot-clé `yamcps-api-<n>` de leur package, `-` si
absent) et les versions de yamcps compatibles selon leur `Requires-Dist` (`any`
sans borne), sans importer les plugins. Sans connecteur installé, le serveur
ne peut pas démarrer.

`search`, `install` et `uninstall` cherchent, installent et désinstallent des
plugins `yamcps-*`. Ces trois actions utilisent les dépôts de paquets déjà configurés pour
pip : PyPI par défaut, ou le dépôt interne défini par `index-url`/`extra-index-url`
dans `pip.conf` ou par `PIP_INDEX_URL`. Aucune option propre à yamcps n’est
nécessaire : configurer pip suffit, identifiants et certificat compris.

`search` affiche le package, sa dernière version, les versions de yamcps
acceptées, le statut, la description et l’index ; installer ensuite le plugin
avec `install`. Chaque mot recherché doit apparaître dans le nom, la
description ou les mots-clés ; sans mot, tous les plugins sont affichés. Le statut
vaut `installed`, `compatible`, `yamcps mismatch` (version de yamcps hors de la
plage du plugin), `API <n> unsupported` (contrat trop récent : mettre à jour
yamcps) ou `unknown` (informations absentes des métadonnées). La recherche accède
au réseau et peut prendre quelques secondes sur PyPI.

`install` accepte l’identifiant du connecteur (`arr`) ou le nom du package
(`yamcps-arr`), avec une plage de versions facultative, et lance `pip install`
avec l’interpréteur de yamcps. La version de yamcps en cours est verrouillée : un
plugin qui en exige une autre échoue au lieu de remplacer le serveur ; pip peut
alors choisir une version plus ancienne du plugin dont les bornes conviennent.
`--upgrade` met à jour un plugin déjà installé. Chemins, URL et options pip sont
refusés. La commande indique ensuite `yamcps doctor --connector <id>` pour
vérifier secrets et paramètres.

`uninstall` lance `pip uninstall` (confirmation de pip, sauf avec `-y`). Les
secrets et paramètres du connecteur restent dans le coffre et le fichier de
configuration. Redémarrer le serveur après une installation ou une
désinstallation. Dans un environnement créé par `uv`, sans pip, utiliser
`uv pip install` ou `uv pip uninstall`.

### `doctor`

```sh
yamcps doctor
yamcps doctor --connector my-api
yamcps doctor --vault ./secrets.yamcps-vault --key-file ./master.yamcps-key
```

Vérifier l’installation en une passe et afficher un rapport `OK`, `WARNING` ou
`ERROR`, avec la commande de correction de chaque problème :

- version de Python et de yamcps ;
- plugins découverts, erreurs de chargement et identifiants en double ;
- configurations et secrets obligatoires manquants, selon la configuration résolue ;
- présence, format, robustesse (au moins 32 caractères aléatoires) et âge (90 jours)
  du token Bearer HTTP, avec `yamcps secrets rotate-token` comme correction ;
- état des modèles RAG déclarés : dossier local, `modules.json`, poids et extra `rag`.
- vérifications propres aux plugins qui en déclarent (préfixées par l’identifiant du
  connecteur, par exemple `my-api/cache`) ;
- commandes ajoutées par les plugins : noms invalides, en conflit avec une commande
  intégrée ou publiés par plusieurs plugins.

| Option | Rôle |
| --- | --- |
| `--connector` | Connecteur à vérifier ; option répétable, tous les plugins par défaut |
| `--config-file` | Fichier JSON des paramètres à vérifier |
| `--vault` et `--key-file` | Coffre et clé à vérifier, fournis ensemble |

Aucune valeur secrète n’est affichée et aucun appel réseau n’est effectué. La commande
importe les plugins sélectionnés et déchiffre le coffre pour vérifier la présence des
secrets ; elle ne démarre pas le serveur, ne modifie ni la configuration ni le coffre et ne
charge aucun modèle. Un token HTTP absent n’est qu’un avertissement, car il n’est requis
que pour `--transport http`.

Code de sortie : `0` sans erreur (les avertissements sont tolérés), `1` si une
vérification échoue, `2` en cas d’usage invalide. Redirigé, le rapport est une liste
séparée par des tabulations avec une ligne d’en-tête ; le résumé est écrit sur stderr.

```sh
yamcps doctor > rapport.tsv || echo "Corriger les erreurs signalées"
```

### `secrets`

Les secrets sont conservés dans un coffre local chiffré. Depuis un terminal,
le démarrage demande uniquement les valeurs manquantes des connecteurs chargés.
Depuis un client MCP sans terminal, les configurer au préalable :

```sh
yamcps secrets set --connector my-api
yamcps secrets set --connector my-api --name token
yamcps secrets list
yamcps secrets delete --connector my-api --name token
yamcps secrets rotate-token
```

`set` demande les valeurs avec saisie masquée ; une saisie vide conserve une valeur
existante. Les modifications sont enregistrées une fois toutes les saisies réussies.
`list` affiche uniquement les noms. Aucun secret ne se transmet avec `--value`.

`rotate-token` remplace le token Bearer HTTP par une valeur aléatoire forte
(`secrets.token_urlsafe`, 43 caractères), l’enregistre dans le coffre avec sa date
de création, puis l’affiche une seule fois sur stdout ; les consignes vont sur
stderr. Le coffre est créé s’il n’existe pas. La date est liée à une empreinte du
token dans le coffre chiffré : un token remplacé ensuite par `secrets set` ou
l’éditeur est considéré comme non daté. Le token n’est jamais un argument CLI ni
écrit dans les logs. Redémarrer le serveur HTTP et mettre à jour les clients après
une rotation.

Le coffre et sa clé sont créés au premier enregistrement :

- Coffre : `~/.local/share/yamcps/secrets.yamcps-vault`.
- Clé : `~/.config/yamcps/keys/master.yamcps-key`.

`yamcps secrets init` permet aussi de les créer explicitement, sans écraser les
fichiers existants. Pour choisir d’autres emplacements, fournir ensemble
`--vault <chemin>` et `--key-file <chemin>` aux commandes `secrets` et `serve`.
Utiliser les mêmes chemins et le même compte local pour configurer et démarrer
le serveur. Redémarrer après une modification.

Sauvegarder la clé séparément du coffre : sa perte rend les secrets irrécupérables.
Protéger les accès à ces fichiers, y compris leurs ACL sous Windows. Ne jamais
placer de secrets dans Git ou dans les dossiers de skills accessibles au client.
Le chiffrement au repos ne protège pas contre un processus ayant accès au coffre
et à sa clé. Yamcps n’est pas un produit qualifié ou certifié ANSSI.

#### Secrets selon les fonctionnalités activées

À partir de yamcps 0.4.0, un connecteur peut demander seulement les secrets
nécessaires à sa configuration. Renseigner d'abord sa sélection de fonctionnalités :

```sh
yamcps configs set --connector arr --name enabled-services --value sonarr,seerr --config-file /chemin/config.json
yamcps secrets set --connector arr --config-file /chemin/config.json
yamcps serve --connector arr --config-file /chemin/config.json
```

Ces paramètres dépendent du plugin ; le moteur ne définit aucun service ARR.
Sans sélection obligatoire, un démarrage sans terminal échoue avant de demander
un secret. `secrets set --name` refuse les secrets inactifs. Les secrets des
fonctionnalités désactivées restent conservés et sont réutilisés à leur réactivation.
Redémarrer après toute modification. Le [contrat développeur](CONTRIBUTING.md#secrets-conditionnels-à-partir-de-yamcps-040)
décrit le hook et son ordre d'appel.

#### Éditeur intégré : `secrets edit`

Ouvrir le coffre dans un éditeur JSON plein écran :

```sh
yamcps secrets edit
yamcps secrets edit --connector my-api
yamcps secrets edit --vault /chemin/secrets.yamcps-vault --key-file /chemin/master.yamcps-key
```

| Action | Touche |
| --- | --- |
| Enregistrer et quitter | `Ctrl+S` |
| Annuler sans enregistrer | `Ctrl+Q` ou `Ctrl+C` |
| Déplacer le curseur | Flèches, `Home`, `End`, `Page Up`, `Page Down` |
| Supprimer une valeur enregistrée | Retirer sa clé du JSON, puis enregistrer |

Les valeurs doivent être des chaînes JSON et les clés normalisées, comme
`YAMCPS_MY_API_TOKEN`, sans doublons. Un JSON invalide affiche un diagnostic :
corriger le texte, puis réessayer `Ctrl+S`.

Les secrets restent **masqués**, même pendant leur modification. Aucun fichier
temporaire en clair ni historique n’est écrit sur disque ; l’enregistrement utilise
le coffre chiffré et sa clé habituels. Pour remplacer un seul secret, utiliser
`secrets set --connector my-api --name token`.

Avec `--connector`, tous les secrets déclarés sont proposés, même ceux des
fonctionnalités désactivées ; les valeurs absentes sont vides et les autres champs
préservés. Sans cette option, seules les valeurs enregistrées sont chargées, sans
importer de plugin, y compris les champs orphelins.

L’éditeur exige un terminal pour stdin et stderr. Les changements restent en mémoire
jusqu’à l’enregistrement ; une annulation ou des valeurs inchangées ne réécrivent
pas le coffre. Une modification concurrente bloque l’enregistrement : rouvrir
l’éditeur. Depuis un client MCP ou un script, configurer les secrets au préalable
dans un terminal. Redémarrer le serveur après modification.

### `configs`

Gérer les paramètres non secrets dans un fichier JSON local :

```sh
yamcps configs set --connector my-api
yamcps configs list
yamcps configs list --connector my-api
yamcps configs delete --connector my-api --name endpoint
```

`set` ouvre l’assistant pour les champs déclarés par le connecteur.
Pour enregistrer une valeur sans interaction :

```sh
yamcps configs set --connector my-api --name endpoint --value https://api.example.com
```

`configs list` présente les colonnes **Name**, **Description**, **Default** et
**Stored value**, y compris les champs déclarés qui ne sont pas encore configurés.
`required` indique l’absence de défaut ; `not configured` indique l’absence de
valeur dans le fichier. Une chaîne vide est affichée `''`. La liste montre les
valeurs enregistrées, sans résoudre les variables d’environnement. Les valeurs
orphelines (plugin absent ou champ non déclaré) restent visibles dans la liste
globale. Avec `--connector`, seul le plugin sélectionné est chargé. Une sortie
redirigée utilise ces quatre colonnes en TSV, avec une ligne d’en-tête.

Le fichier par défaut est `~/.config/yamcps/config.json`. L’option `--config-file`
permet d’en choisir un autre. Ne jamais y enregistrer de secrets.
Une valeur enregistrée prévaut sur une variable d’environnement, puis sur le
défaut du connecteur. Supprimer une valeur rétablit cette résolution sans effacer
les fichiers qu’elle désigne. Redémarrer le serveur après une modification.

#### Éditeur intégré : `configs edit`

Ouvrir le fichier de configuration dans un éditeur JSON plein écran :

```sh
yamcps configs edit
yamcps configs edit --connector my-api
yamcps configs edit --config-file /chemin/config.json
```

| Action | Touche |
| --- | --- |
| Enregistrer et quitter | `Ctrl+S` |
| Annuler sans enregistrer | `Ctrl+Q` ou `Ctrl+C` |
| Déplacer le curseur | Flèches, `Home`, `End`, `Page Up`, `Page Down` |
| Supprimer une valeur enregistrée | Retirer sa clé du JSON, puis enregistrer |

La coloration syntaxique distingue les clés et les valeurs JSON. Les modifications
restent en mémoire jusqu’à l’enregistrement. Un JSON invalide affiche un diagnostic
sans quitter l’éditeur : corriger le texte, puis réessayer `Ctrl+S`. Les valeurs
doivent être des chaînes et les clés des noms normalisés comme
`YAMCPS_MY_API_ENDPOINT`. Les clés en double sont refusées.

Avec `--connector`, l’éditeur affiche uniquement les champs **déclarés** par ce
plugin et préserve tous les autres champs, y compris les champs historiques non
déclarés. Les configurations absentes sont proposées avec leur défaut ou une chaîne
vide. Sans `--connector`, seules les valeurs enregistrées sont chargées, sans importer de plugin ; on peut
également modifier les champs orphelins.

Une modification concurrente du fichier est détectée et empêche
l’enregistrement : rouvrir l’éditeur pour repartir de la dernière version. Une
annulation ne réécrit pas les fichiers. Un enregistrement identique aux valeurs
déjà stockées ne les réécrit pas non plus ; enregistrer les champs proposés dans
une vue filtrée peut compléter le fichier avec leurs défauts. L’éditeur
exige un terminal pour stdin et stderr ; dans les scripts ou depuis un client MCP,
utiliser `configs set --value`. Redémarrer le serveur après modification.

### `models`

Un modèle sémantique est facultatif : l’installer uniquement si un plugin utilisé
en a besoin pour sa recherche sémantique. Consulter sa documentation pour choisir
un modèle compatible et le configurer. La recherche lexicale fonctionne sans modèle.

Installer l’extra `rag`, puis télécharger un modèle compatible avec le plugin :

```sh
python -m pip install 'yamcps[rag]'
yamcps models download sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2
```

L’extra `rag` fournit les dépendances de téléchargement et d’exécution du modèle.
L’argument `repo_id` désigne le dépôt du modèle ; `--revision` choisit sa version
et `--destination` son dossier local. La commande retourne le chemin du modèle téléchargé : le
renseigner
dans la configuration du plugin, puis ingérer les documents dans un nouvel index.
Le téléchargement n’active pas le modèle automatiquement et le serveur ne
télécharge aucun modèle au démarrage.
Pour un transfert hors ligne, télécharger le modèle sur une machine connectée,
puis copier son dossier vers la machine du serveur. Installer aussi `yamcps[rag]`
sur cette machine et configurer le plugin avec le nouveau chemin local.

### `new-plugin`

```sh
yamcps new-plugin my-api
yamcps new-plugin my-api --directory ~/projets
```

Créer le projet autonome `yamcps-my-api` d’un nouveau connecteur : `pyproject.toml`
Hatchling avec son entry point et la dépendance `yamcps>=0.5.0,<0.6`, package
`yamcps_my_api` avec un outil `my_api_status` et un skill `my-api-use`, tests basés
sur `yamcps.testing` et README. Le nom est l’identifiant du connecteur, en kebab-case
et sans le préfixe `yamcps-`. Un dossier existant n’est jamais écrasé (code 2). La
commande affiche ensuite les étapes d’installation et de test du projet ; le guide de
contribution détaille les contrats à respecter pour le faire évoluer.

### `serve`

Lancer le serveur avec les configurations et secrets enregistrés :

```sh
yamcps serve
yamcps serve --connector my-api
yamcps serve --transport http --port 8000
```

| Option | Rôle |
| --- | --- |
| `--connector` | Sélectionner un connecteur ; option répétable |
| `--debug` | Activer DEBUG, sauf si `--log-level` est explicite |
| `--log-level` | Niveau du moteur et des connecteurs : DEBUG, INFO (défaut), WARNING, ERROR, CRITICAL |
| `--log-rotation` | Taille de rotation en octets, entier positif (défaut : 1000000) |
| `--log-path` | Fichier de log (défaut : `~/.config/yamcps/yamcps.log`) |
| `--transport` | Choisir `stdio` (par défaut) ou `http` |
| `--ip` | Adresse IPv4 ou IPv6 d’écoute HTTP (`127.0.0.1` par défaut), ignorée en stdio |
| `--allow-remote` | Autoriser `--ip 0.0.0.0` ou `--ip ::` (écoute sur toutes les interfaces), HTTP seulement |
| `--allowed-origin` | Origine navigateur acceptée en plus des origines loopback ; option répétable, HTTP seulement |
| `--port` | Choisir le port HTTP (8000 par défaut) |
| `--token-max-age` | Âge maximal du token Bearer en jours avant avertissement (90 par défaut, `0` désactive), HTTP seulement |
| `--config-file` | Choisir le fichier JSON des paramètres non secrets |
| `--vault` et `--key-file` | Choisir ensemble le coffre et sa clé |

Sans `--connector`, tous les connecteurs installés sont chargés par ordre
alphabétique. Répéter cette option pour en sélectionner plusieurs, dans l’ordre
fourni. Redémarrer le serveur après l’installation d’un connecteur.

Pour diagnostiquer un problème :

```sh
yamcps serve --connector my-api --debug
yamcps serve --transport http --debug
```

Les logs indiquent la date, le niveau et le composant. Les étapes de découverte,
chargement, configuration et enregistrement apparaissent en mode détaillé. Les
connecteurs utilisant le logger `yamcps.connectors.<identifiant>` partagent cette
sortie, y compris pendant les appels aux outils. Sans `--debug`, le niveau reste
INFO. Les logs sont écrits sur stderr et dans le fichier obligatoire
`~/.config/yamcps/yamcps.log` (UTF-8). Le dossier est créé automatiquement.
La rotation conserve cinq archives (`.1` à `.5`) ; un fichier existant est complété.
Un fichier impossible à ouvrir empêche le démarrage avec un diagnostic sur stderr.
Les trois options `--log-*` peuvent aussi précéder la commande pour les commandes
d’administration, par exemple `yamcps --log-path /tmp/yamcps.log connectors list`.
Exemple : `yamcps serve --log-level DEBUG --log-rotation 2000000 --log-path /tmp/yamcps.log`.
Dans un client stdio, ajouter `"--debug"`
à la liste `args` et consulter ses journaux serveur.

## Consulter les skills

Les skills fournis par les connecteurs sont consultables comme ressources MCP. Les clients prenant
en charge l’extension
`io.modelcontextprotocol/skills` peuvent découvrir les skills avec `skills/list`
et obtenir leur manifeste avec `skills/get`.

Les skills sont des instructions et des fichiers consultables : yamcps ne les
installe pas dans les agents et n’exécute pas leurs scripts. Leur utilisation
dépend des fonctionnalités du client. Redémarrer le serveur après toute
modification des fichiers ou installation d’un plugin.

## Résoudre les erreurs courantes

Commencer par `yamcps doctor` (avec les mêmes `--connector`, `--config-file`,
`--vault` et `--key-file` que `serve`) : il signale la plupart des problèmes
ci-dessous et la commande qui les corrige.

- **Commande introuvable** : activer l’environnement virtuel ou utiliser le chemin
  absolu de son exécutable `yamcps`.
- **Connecteur inconnu** : vérifier son installation dans le même environnement
  que yamcps et consulter `yamcps connectors list`.
- **Erreur de chargement ou d’enregistrement** : consulter stderr ; le diagnostic
  identifie le connecteur. Vérifier ses dépendances et sa configuration.
- **`plugin API version N is not supported`** : le plugin implémente une version
  du contrat que cette version de yamcps ne charge pas ; suivre l’indication du
  message (mettre à jour yamcps ou le plugin).
- **`does not declare api_version`** (avertissement) : le plugin est chargé comme
  version 1 ; son auteur peut ajouter `api_version = 1` à la classe du connecteur.
- **Port occupé** : choisir un autre port avec `--port` et adapter l’URL du client.
- **Skill absent** : vérifier que son connecteur est sélectionné et que le client
  sait lire les ressources MCP ou l’extension Skills.

- **`--ip 0.0.0.0 listens on every network interface`** : ajouter `--allow-remote`
  ou indiquer l’adresse d’une seule interface.
- **HTTP 403 `invalid_origin`** : la requête vient d’une page web dont l’origine
  n’est pas autorisée ; l’ajouter avec `--allowed-origin` si elle est légitime.

HTTP reste local par défaut ; toute écoute réseau via `--ip` nécessite un contrôle d’accès adapté.

## Dépôts des plugins

| Plugins | Dépôt |
| --- | --- |
| Documents / RAG métier | [yamcps-docs](https://github.com/JoReci2/yamcps-docs) |
| Sonarr, Radarr, Prowlarr et Seerr | [yamcps-arr](https://github.com/JoReci2/yamcps-arr) |
| Skills de développement | [yamcps-extras](https://github.com/JoReci2/yamcps-extras) |

Les plugins publiés se recherchent avec `yamcps connectors search` et s’installent avec
`yamcps connectors install <nom>`.

## Développement

Le [guide de contribution](CONTRIBUTING.md) regroupe les informations destinées
aux développeurs : architecture, API, contrats des connecteurs et validations.

