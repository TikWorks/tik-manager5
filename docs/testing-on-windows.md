# Testing Tik Manager 5 on Windows

This guide starts from a Windows 10 or 11 computer with nothing installed. It takes about
30 minutes. You will:

1. install three free tools,
2. download Tik Manager 5,
3. make a small test project,
4. open it in the hub (the desktop app),
5. save and publish from Maya (optional, needs Maya 2025 or newer),
6. try one of your Tik Manager 4 projects (optional).

Everything you type goes into a **Command Prompt** window. To open one: press the Windows
key, type `cmd`, press Enter. Type or paste each command, then press Enter. Lines starting
with `REM` are notes; you don't need to type them.

---

## Step 1: Install Python

1. Go to https://www.python.org/downloads/windows/ and download the latest
   **Python 3.13** "Windows installer (64-bit)".
2. Run it. On the first screen, **tick "Add python.exe to PATH"** at the bottom. This matters.
3. Click **Install Now** and wait until it says it finished.

Check it: open a **new** Command Prompt and type:

```
python --version
```

You should see `Python 3.13.x` (3.11 or newer is fine). If Windows opens the Microsoft Store
instead, the PATH box was not ticked: run the installer again, choose **Modify**, and tick
"Add Python to environment variables".

## Step 2: Install the .NET 10 SDK

The hub is built with .NET.

1. Go to https://dotnet.microsoft.com/download/dotnet/10.0
2. In the **SDK** column, download the **Windows x64** installer and run it.

Check it in a **new** Command Prompt:

```
dotnet --version
```

You should see a number starting with `10.`.

## Step 3: Download Tik Manager 5

1. Open https://github.com/masqu3rad3/tik-manager5/tree/claude/project-thread-0jenaa
   (sign in to GitHub if asked).
2. Click the green **Code** button, then **Download ZIP**.
3. Right-click the downloaded ZIP, choose **Extract All...**, and extract it to `C:\`.
4. You now have a folder like `C:\tik-manager5-claude-project-thread-0jenaa`.
   Rename it to `C:\tik-manager5` to keep the commands short.

## Step 4: Install the engine

In a Command Prompt:

```
cd C:\tik-manager5
python -m venv .venv
.venv\Scripts\activate
pip install -e ".[dev]"
```

The third line turns on a private Python for Tik Manager; your prompt now starts with
`(.venv)`. **Every time you open a new Command Prompt for this guide, run these two lines
first:**

```
cd C:\tik-manager5
.venv\Scripts\activate
```

Check it:

```
tik --version
```

You should see `tik 5.0.0.dev0`.

Optional: run the automatic tests (about two minutes). The last line should say
`passed` with no `failed`:

```
pytest -q
```

## Step 5: Make a test project

This creates a project at `C:\TikTest\MyShow` with an asset and a shot:

```
tik init C:\TikTest\MyShow --name "My Show"
tik create subproject C:\TikTest\MyShow Assets/Hero --type asset
tik create task C:\TikTest\MyShow Assets/Hero/model --categories Model,Rig,LookDev
tik create subproject C:\TikTest\MyShow Sequences/SEQ010/SH010 --type shot
tik create task C:\TikTest\MyShow Sequences/SEQ010/SH010/anim --categories Layout,Animation
tik info C:\TikTest\MyShow
```

The last command prints a summary: one project, a few subprojects, two tasks and five
categories.

## Step 6: Open the hub

```
dotnet run --project hub\src\Tik.Hub -- C:\TikTest\MyShow --python C:\tik-manager5\.venv\Scripts\python.exe
```

The first time, this downloads parts and builds the app, which can take a minute or two. A
window opens showing "My Show". Click through **Assets > Hero > model > Model**. It is
empty for now, because nothing has been saved yet. Leave the hub open.

If Windows Firewall asks about network access, you can click **Cancel**. The hub only
talks to its helper on your own computer.

## Step 7: Save and publish from Maya (optional)

Needs **Maya 2025 or newer**. Maya 2024 and older use a Python that is too old for now.

1. Open a new Command Prompt, run the two "every time" lines from Step 4, then tell Maya
   which project to use and start it. Change `2025` if you have a different version:

   ```
   set TIK_PROJECT_ROOT=C:\TikTest\MyShow
   "C:\Program Files\Autodesk\Maya2025\bin\maya.exe"
   ```

2. In File Explorer, open `C:\tik-manager5\bridge\tik_bridge\maya_setup`. Drag
   **dragAndDropMe.py** into Maya's 3D viewport. A message says Tik Manager is installed, and
   a **Tik Manager** menu and shelf appear. You only do this once.
3. Make something simple, like a cube.
4. Choose **Tik Manager > Panel**. In the panel:
   - **Save New Work**: pick `Assets / Hero / model / Model`, keep the name `main`, then
     confirm. This saves version 1 (`v001`).
   - Move the cube, then click **Increment Version**. This saves `v002`.
   - Click **Publish Scene**. This makes the first publish version.
5. Go back to the hub, click **Refresh**, and open **Assets > Hero > model > Model**. You
   should see the work `model_Model_main` with `v001` and `v002` (with thumbnails), and a
   publish version on the **Publish** tab. While Maya has the file open, the hub shows
   "open by" your name.
6. In the hub, select `v001` and click **Open in Maya**. Maya opens that file. If the hub
   can't find Maya, set its path in the hub's **Settings**.

## Step 8: Try a Tik Manager 4 project (optional)

**Use a copy of the project, not the original.** The import adds a hidden `.tik` folder
next to your files; it never moves or changes your files.

1. Copy a TM4 project folder, for example to `C:\TikTest\TM4copy`.
2. First, a dry run. It only reports what it would do and writes nothing:

   ```
   tik import-tm4 C:\TikTest\TM4copy --dry-run
   ```

3. If the report looks right, import it, then open it in the hub:

   ```
   tik import-tm4 C:\TikTest\TM4copy
   dotnet run --project hub\src\Tik.Hub -- C:\TikTest\TM4copy --python C:\tik-manager5\.venv\Scripts\python.exe
   ```

If your TM4 project keeps its database in a separate folder, add
`--database "path\to\tikDatabase"` to both import commands.

---

## If something goes wrong

- **"python" or "tik" is not recognized:** you are in a new Command Prompt. Run the two
  "every time" lines from Step 4.
- **The hub says it can't start the engine:** check the `--python` path in Step 6 points at
  `C:\tik-manager5\.venv\Scripts\python.exe`.
- **Maya says to open a scene inside a Tik Manager project:** Maya was started without the
  `set TIK_PROJECT_ROOT=...` line. Close Maya and start it again as in Step 7.
- **The Maya panel says there are no categories:** create a task first (Step 5).
- **Anything else:** copy the full error text, or take a screenshot, and send it in the
  project thread.

To start over, delete `C:\TikTest`. To remove everything, also delete `C:\tik-manager5`,
and in Maya delete `tik_bridge.mod` from `Documents\maya\modules`.
