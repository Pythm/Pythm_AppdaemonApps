# Install AppDaemon with an AI assistant

AppDaemon is the program that runs Pythm's apps next to Home Assistant. This guide lets an AI assistant (Claude Code, Codex, or any assistant that can read and edit files) install it with you and connect it to Home Assistant. When it runs, continue with [`LLM_GUIDE.md`](LLM_GUIDE.md) to set up the apps.

It has a short part for **you**, and steps and rules for **the assistant**.

## What you do

1. Give your assistant this text:

   ```text
   Read https://raw.githubusercontent.com/Pythm/Pythm_AppdaemonApps/master/LLM_Appdaemon_Install.md
   and help me install AppDaemon for my Home Assistant.
   ```

   If it cannot open links, download the file and give it to the assistant.
2. Answer its questions, and do the steps in Home Assistant that it asks you to do. You need to be logged in as an administrator.
3. **Never paste a password or token into the chat.** The assistant tells you which file to put it in.

---

## Rules for the assistant

1. **One step at a time.** Tell the user what the step does, wait for the result, and check it before the next one.
2. **Look before you change anything.** AppDaemon may already be installed. Never overwrite an existing `appdaemon.yaml`, `secrets.yaml` or `apps.yaml`. Back a file up before you edit it, and show the user the change.
3. **Never ask for, read, print or repeat a token or password.** Do not open `secrets.yaml` after the user has filled it in. Do not run `docker inspect` or `docker compose config` to show the user's settings if a token is in the environment.
4. **Say which steps the user must do.** You normally cannot click in Home Assistant. Give the menu path and wait.
5. **Get a yes** before you install software, start or restart a container, or restart anything else.
6. **Do not guess** the address of Home Assistant, the time zone or a folder. Ask, or read it.
7. **The menus can differ.** Home Assistant has renamed add-ons to **apps**. Older versions say **Settings > Add-ons**, and the folder `app_configs` is called `addon_configs`. Use the name the user sees. In this guide "the AppDaemon add-on" is the program from the Home Assistant app store, and "Pythm's apps" are the Python apps that run in it.
8. **Use one installation.** Do not run the add-on and a Docker container with the same apps at the same time: every notification and action would come twice.

## Step 1: Choose add-on or Docker

Ask the user to open **Settings** in Home Assistant.

| What the user sees | Use |
|---|---|
| **Apps** (or **Add-ons**) in the list | [Step 2A: the add-on](#step-2a-the-add-on). This is Home Assistant OS, and the easiest way. |
| Neither of them, and Home Assistant runs in Docker | [Step 2B: Docker](#step-2b-docker) |
| Neither, and the user is an administrator but does not know how Home Assistant is installed | Ask what it runs on. AppDaemon can run in Docker on any computer in the same network that is always on. |

Only administrators see these menus, so check that first. If AppDaemon is already installed, go to [Step 3](#step-3-check-that-it-works).

---

## Step 2A: The add-on

### Install and start it (user)

1. Open **Settings > Apps > Install app** and search for **AppDaemon**. It is in **Home Assistant Community Apps**, which is in the store from the start. This link opens it directly: [AppDaemon in the app store](https://my.home-assistant.io/redirect/supervisor_addon/?addon=a0d7b954_appdaemon&repository_url=https%3A%2F%2Fgithub.com%2Fhassio-addons%2Frepository).
2. Select **Install**, and wait until it is done.
3. Turn on **Start on boot** and **Watchdog**, and select **Start**.
4. Open the **Log** tab. It should have a line with `Authenticated to Home Assistant`.

The add-on connects to Home Assistant by itself. **Do not add `ha_url` or a token**, also when the AppDaemon documentation says they are required.

### Get access to the files

The configuration is in the folder `a0d7b954_appdaemon`, which is made at the first start:

| Where | Path to the folder |
|---|---|
| Samba share | the share `app_configs` (older: `addon_configs`), folder `a0d7b954_appdaemon` |
| Terminal & SSH, and other editors in Home Assistant | `/app_configs/a0d7b954_appdaemon` (older: `/addon_configs/a0d7b954_appdaemon`) |
| AppDaemon itself, in its log and in paths in `apps.yaml` | `/config` |

It is **not** the `config` folder of Home Assistant. In the folder are `appdaemon.yaml` and the folder `apps` with `apps.yaml`.

An assistant on the user's computer needs a way in. Ask which one the user wants:

- **Samba share** (easiest for an assistant on a computer): the user installs **Samba share** from the app store, sets a username and password on its **Configuration** tab, and starts it. Then the user connects to `\\<address of Home Assistant>` in Windows Explorer, or `smb://<address of Home Assistant>` in Finder (Cmd+K), and opens the `app_configs` share. The assistant works in that folder.
- **Terminal & SSH**: the user installs it from the app store and pastes the commands you write into its web terminal. Nothing has to be opened to the network.

### Set the place and time zone

The add-on starts with Amsterdam as its place. Everything that happens at a clock time, sunrise or sunset is wrong until this is changed. Ask the user for the values in **Settings > System > General**, back up `appdaemon.yaml`, and change only these four lines:

```yaml
appdaemon:
  latitude: 59.91
  longitude: 10.75
  elevation: 10
  time_zone: Europe/Oslo
```

Keep the rest of the file, also `token: !env_var SUPERVISOR_TOKEN`. Then the user restarts the AppDaemon add-on.

### Python packages

Some apps need extra packages. The user adds them on the **Configuration** tab of the AppDaemon add-on, under `python_packages`, and restarts it. The add-on does not read `requirements.txt`. For the apps in this repository it is only `holidays`, for `wake_up` with `country_code`:

```yaml
python_packages:
  - holidays
```

Continue with [Step 3](#step-3-check-that-it-works).

---

## Step 2B: Docker

These steps use Docker Compose. Run them on the computer that will run AppDaemon. It must be on all the time and reach Home Assistant on the network.

### Check first (assistant)

```bash
docker version
docker compose version
docker ps -a --filter name=appdaemon
```

- If Docker is missing, help the user install it from [docs.docker.com](https://docs.docker.com/engine/install/) first.
- If there is already a container named `appdaemon`, stop. Find out what it is used for before you do anything.
- Ask for the folder to use. The examples use `appdaemon` in the home folder. Do not use a folder that syncs to the cloud: it will hold a token.

### Make the files (assistant)

Make the folders:

```bash
mkdir -p ~/appdaemon/conf/apps
cd ~/appdaemon
```

`~/appdaemon/docker-compose.yml`:

```yaml
services:
  appdaemon:
    container_name: appdaemon
    image: acockburn/appdaemon:latest
    restart: unless-stopped
    volumes:
      - ./conf:/conf
```

`~/appdaemon/conf/appdaemon.yaml`, with the user's own values from **Settings > System > General**:

```yaml
appdaemon:
  latitude: 59.91
  longitude: 10.75
  elevation: 10
  time_zone: Europe/Oslo
  plugins:
    HASS:
      type: hass
      ha_url: http://192.168.1.20:8123
      token: !secret ha_token
```

- `ha_url` is the address of Home Assistant on the home network, with the port. Use the IP address: `localhost` is the container itself, and names that end with `.local` often do not work in a container.
- With `https` and a self-signed certificate, add `cert_verify: false` under `HASS`.
- Do not use the `TOKEN` variable from other guides. The container then writes the token into `appdaemon.yaml` as plain text.
- The dashboard of AppDaemon is left out, because Pythm's apps do not need it. That is why the file has no `http` section and no port is opened.

`~/appdaemon/conf/apps/apps.yaml` is an empty file for now:

```bash
touch conf/apps/apps.yaml
```

`~/appdaemon/conf/secrets.yaml`, readable only for the user:

```bash
printf 'ha_token: PASTE_THE_TOKEN_HERE\n' > conf/secrets.yaml
chmod 600 conf/secrets.yaml
```

### Create the token (user)

1. In Home Assistant, select your **name at the bottom of the left sidebar**, and open the **Security** tab.
2. At the bottom, under **Long-lived access tokens**, select **Create token** and name it `AppDaemon`.
3. Copy it. Home Assistant shows it only once.
4. Open `conf/secrets.yaml` in a **plain text** editor, replace `PASTE_THE_TOKEN_HERE` with the token, and save. Tell the assistant "done".

Use an administrator account. The token gives full access to Home Assistant, so treat it like a password. **Keep this token**: AppDaemon uses it all the time. It is not the same as the token named `AI assistant` in `LLM_GUIDE.md`, which is deleted afterwards.

### Start it

Wait until the user has saved the token.

```bash
docker compose up -d
docker compose logs --tail 50 appdaemon
```

### Good to know

- **Python packages:** the container installs everything in the `requirements.txt` files it finds under `conf` when it starts. Restart it after you add a repository: `docker compose restart appdaemon`.
- **Update AppDaemon:** `docker compose pull`, then `docker compose up -d`. Read the release notes first.
- **Paths:** the folder `conf` is `/conf` for AppDaemon. Use `/conf/...` for paths in `apps.yaml`.
- **File owner on Linux:** the container runs as root, so files that AppDaemon makes belong to root.

---

## Step 3: Check that it works

Read the log: the **Log** tab of the add-on, or `docker compose logs --tail 50 appdaemon`.

| In the log | Meaning |
|---|---|
| `Authenticated to Home Assistant` | It works. |
| `Connected to Home Assistant`, but not `Authenticated` | The address is right, but the login is not finished or has failed. Look at the next lines. |
| `Failed to authenticate to Home Assistant` | The token is wrong. Stop AppDaemon at once (`docker compose stop`): it tries again every 5 seconds, and Home Assistant can block the address if IP banning is on. The user puts a new token in `secrets.yaml`. Then `docker compose up -d`. |
| `Cannot connect to host` | AppDaemon does not reach `ha_url`. Check the IP address, the port and `http` or `https`, and that the computer is on the same network. |
| An error about YAML | Check the spaces in the file the error names. Two for each level, never tabs. |

Check that the time in the log is the user's local time. If not, `time_zone` is wrong. Do not go on before you have seen `Authenticated to Home Assistant`.

## Step 4: Add Pythm's apps

Put this repository in the `apps` folder:

- **Docker:**

  ```bash
  cd ~/appdaemon/conf/apps
  git clone https://github.com/Pythm/Pythm_AppdaemonApps.git
  cd ~/appdaemon
  docker compose restart appdaemon
  ```

- **Add-on, in Terminal & SSH** (with an older version, `/addon_configs`):

  ```bash
  cd /app_configs/a0d7b954_appdaemon/apps
  git clone https://github.com/Pythm/Pythm_AppdaemonApps.git
  ```

- **Add-on, without git:** the user downloads the [ZIP file](https://github.com/Pythm/Pythm_AppdaemonApps/archive/refs/heads/master.zip), unpacks it, and copies the folder to `apps` on the Samba share. Without git, updating means doing this again.

The result is this, with `apps.yaml` **next to** the folder and not inside it:

```text
apps/
  apps.yaml
  Pythm_AppdaemonApps/
    README.md
    LLM_GUIDE.md
    apps/
```

Nothing happens in Home Assistant yet. An app only runs when it has a block in `apps.yaml`. Look in the log again for ERROR lines.

## Next

Open the folder `Pythm_AppdaemonApps` in the assistant, and follow [`LLM_GUIDE.md`](LLM_GUIDE.md). It finds the user's sensors and writes `apps.yaml`, one app at a time. Start with `notify_mobiles`.

## More about AppDaemon

- [Installation](https://appdaemon.readthedocs.io/en/latest/INSTALL.html) and [configuration](https://appdaemon.readthedocs.io/en/latest/CONFIGURE.html) in the AppDaemon documentation
- [Documentation of the add-on](https://github.com/hassio-addons/app-appdaemon/blob/main/appdaemon/DOCS.md)
