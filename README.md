\
# MeshBeacon OKI

> **Originally based on the work of Sal Mancuso (W6SAL) and the MeshBeacon project:**  
> https://github.com/salmancuso/MeshBeacon

**Automated information broadcasting for MeshCore networks**

MeshBeacon OKI is an expanded fork of the original MeshBeacon project, focused on supporting the Dayton MeshCore and OKI Mesh communities. It provides a modular collection of Python broadcasters that automatically retrieve information from public APIs and publish concise updates over MeshCore channels.

The system is designed for unattended operation on Raspberry Pi, Linux, macOS, or Windows systems connected to a MeshCore node via Bluetooth LE or USB.

---

# Table of Contents

- System Overview
- Architecture
- Installation
- Configuration
- Core Message Utility
- Broadcast Modules
- Automated Scheduling
- Hardware Notes
- Troubleshooting
- Contributing
- Credits
- License

---

# System Overview

Every broadcaster follows the same workflow:

1. Retrieve data from an API or local source.
2. Format messages for MeshCore packet limits.
3. Connect to a MeshCore node.
4. Resolve the configured channel.
5. Broadcast the message.
6. Disconnect cleanly.

All communication is handled through **meshcore_send.py**, allowing new broadcasters to be added with minimal code duplication.

## Included Broadcasters

### Community

- dayton_mesh_broadcast.py
- public_welcome_broadcast.py
- hamvention_broadcast.py
- hamvention_info_broadcast.py

### Weather & Emergency

- weather_broadcast.py
- skywarn_broadcast.py
- earthquake_broadcast.py
- aes_outage_broadcast.py

### Radio

- solar_broadcast.py
- sotapota_broadcast.py

### News & Information

- wdtn_news_broadcast.py
- npr_news_broadcast.py
- traffic_broadcast.py
- gas_broadcast.py
- finance_broadcast.py
- sports_broadcast.py
- ohio_sports_broadcast.py
- potatomesh_broadcast.py
- calendar_broadcast.py

---

# Architecture

```
Data Sources
      │
      ▼
Broadcast Script
      │
      ▼
meshcore_send.py
      │
      ▼
MeshCore Device
      │
      ▼
Configured MeshCore Channel
```

---

# Installation

## Requirements

- Python 3.9+
- MeshCore-compatible device
- Bluetooth LE or USB connection

Install dependencies:

```bash
pip install -r requirements.txt
```

Linux users are encouraged to create a persistent `/dev/meshcore0` udev symlink for reliable unattended operation.

---

# Configuration

MeshCore connection settings are configured through environment variables or your existing MeshCore configuration.

Typical settings include:

- MESHCORE_MODE
- MESHCORE_BLE_ADDR
- MESHCORE_PIN
- MESHCORE_PORT
- MESHCORE_BAUD

Channels are defined inside `meshcore_send.py`.

---

# Core Message Utility

Examples:

```bash
python meshcore_send.py --list-channels

python meshcore_send.py --channel public "Hello Mesh!"
```

All broadcasters automatically enforce MeshCore packet size limits.

---

# Broadcast Modules

| Category | Modules |
|-----------|---------|
| Community | Dayton Mesh, Public Welcome, Hamvention Welcome, Hamvention Info |
| Weather | Weather, Skywarn, Earthquakes, AES Outages |
| Radio | Solar Conditions, SOTA/POTA |
| News | WDTN News, NPR News |
| Transportation | Traffic, Gas Prices |
| Information | Finance, Sports, Ohio Sports, PotatoMesh, Calendar |

Each broadcaster is independent and can be scheduled separately.

---

# Automated Scheduling

Each broadcaster is intended to run from:

- cron
- systemd timers
- Windows Task Scheduler
- Docker
- Other schedulers

Different broadcasters can run at different intervals depending on how frequently their information changes.

---

# Hardware Notes

Supported platforms:

- Raspberry Pi
- Ubuntu/Linux
- macOS
- Windows

Supported MeshCore hardware includes:

- Heltec V3
- LilyGO T-Deck
- RAK WisBlock
- Other MeshCore-compatible devices

Bluetooth LE and USB Serial are both supported.

---

# Troubleshooting

Useful commands:

```bash
python meshcore_send.py --list-channels
```

Verify:

- Bluetooth connection
- Serial device
- Channel configuration
- MeshCore channel secrets

Use `--dry-run` whenever available to preview broadcasts without transmitting.

---

# Contributing

Pull requests are welcome.

Ideas include:

- New broadcasters
- Additional regional information feeds
- Bug fixes
- Documentation improvements
- Performance enhancements

The project is intentionally modular to make adding new broadcasters straightforward.

---

# Credits

MeshBeacon OKI is based on the original **MeshBeacon** project by **Sal Mancuso (W6SAL)**.

Original project:

https://github.com/salmancuso/MeshBeacon

This fork expands the original project with:

- Dayton MeshCore support
- OKI Mesh support
- Additional regional broadcasters
- Hamvention support
- Community onboarding broadcasts
- Local news, weather, traffic, finance, outage, and sports feeds
- Numerous usability improvements and additional automation

Many thanks to Sal for creating the original project and making it available to the amateur radio community.

---

# License

See the LICENSE file included with this repository.
