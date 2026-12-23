# Troubleshooting

First step for any problem: **Help → Copy diagnostics** — it copies versions, your GPU, paths and the last log lines
(tokens and keys removed). Paste that into a bug report. On a Linux server, start with `zazen doctor` and `zazen logs`.

## The app doesn't open / the window is blank
- Wait 10–20 seconds on the first start (it unpacks and starts its server).
- Another copy may be stuck: open Task Manager, end `ZenHarness.exe` and `llama-server.exe`, start again.
- Logs: `%LOCALAPPDATA%\ZenHarness\logs\app_window.log` and `app_server.log`.

## "127.0.0.1 didn't send any data" / the app can't reach its server
Something else is using port 8765. Close other copies of Zazen, or change the port in Settings → Connect apps
(then restart). Programs the agent built should use other ports; the app stops any of them that grab its own ports.

## A model won't load
- **Out of memory / "bad allocation"** — the model plus its context is too big. In Settings → Models choose a smaller
  context (e.g. 32K), a lighter KV cache (`q8_0`), or a smaller model/quantization. Mixture-of-experts models: raise
  **CPU expert layers**.
- **Very slow (1–5 words/s) on a graphics card** — the model and its context didn't fit in the free video memory. The
  app warns when this happens ("Replies will be much slower"), lists what is using the memory, and can switch to a
  context that fits. Otherwise close GPU-heavy programs (games, browsers with many video tabs) and choose **Reload
  model**, or set both cache precisions to 4-bit in Settings → Hardware: about twice the context fits (60K on an
  8 GB card with Bonsai 2 27B), but answers may be less accurate.
- **"The GPU runtime for this PC isn't installed yet"** — run setup: Settings → Hardware → **Set up for this PC**.
- **Setup says no runtime can use your card** — update the graphics driver (NVIDIA: CUDA 12 support; AMD: Adrenalin;
  Intel: Arc driver), then **Detect again**. You can also pick **Vulkan** in Settings → Hardware → Runtime: it works
  on every vendor.
- **The wrong graphics card is used** — choose it in Settings → Hardware → Graphics card.
- **No graphics card with 8 GB or more** — the model runs on the CPU, very slowly. It is not a supported setup.
- **Your PC freezes with a large model** — system RAM ran out. Large mixture-of-experts models need 32 GB RAM to be
  comfortable; on 16 GB, use a smaller model or context.

## Answers are wrong or it goes in circles
Small local models make mistakes on long tasks. Give it a concrete hint, ask for one step at a time, switch that chat
to a larger model, or enable the cloud advisor (Settings → Agent).

## Web search doesn't work
It needs internet access. Search engines occasionally rate-limit; wait a minute and retry.

## Other apps can't connect (API/MCP)
- Settings → Connect apps → **Test connection**.
- Check the token (regenerating it breaks old configs) and the port.
- If the app is closed, turn on **Run in the background at sign-in**, or use MCP over stdio (it starts the app).

## Starting over
Quit the app, rename `%LOCALAPPDATA%\ZenHarness\settings.json` (your chats and models stay), start again — you get
default settings and the Welcome screen.
