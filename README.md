# DIY EleKtronics Titcoin Stratum Bridge

**Version 1.0.0-beta**

A lightweight Python-based Stratum V1 mining bridge designed to connect SHA-256d mining hardware directly to a local Titcoin Core node.

Developed and adapted by DIY EleKtronics with development assistance from ChatGPT by OpenAI.

## Project Overview

This project allows hobby miners to operate their own private Titcoin solo mining pool without relying on third-party mining pool services.

Mining work is obtained directly from a local Titcoin Core node, distributed to connected miners, validated by the Stratum Bridge, and submitted to the Titcoin network when a valid block is discovered.

## Project Status

- Working beta release
- Successfully tested with Titcoin Core
- Successful Titcoin block discovery and acceptance
- Tested with Bitaxe mining hardware
- ESP32 mining connectivity tested
- Windows deployment tested
- Default developer donation: 0%

This is an experimental hobby mining project. Mining rewards are not guaranteed.

## Features

- Stratum V1 mining protocol
- SHA-256d mining
- Direct Titcoin Core JSON-RPC communication
- Automatic block template polling
- Server-side share validation
- Automatic block submission
- Configurable fixed share difficulty with fractional difficulty support
- Version rolling support
- Multiple miner connections
- Console and file logging
- Configurable payout address
- No mandatory developer mining fees

## Hardware

Intended for compatible SHA-256d mining devices, including:

- Bitaxe
- ESP32 NerdMiner-style devices
- DIY EleKtronics ESP32 miners
- Other compatible Stratum V1 mining hardware

ESP32 miners are primarily intended for educational and experimental mining due to their limited hashrate.

Compatibility may vary by device and firmware.

## Requirements

- Python 3.10 or newer
- Titcoin Core
- Fully synchronized Titcoin blockchain
- Valid Titcoin wallet address
- Compatible mining hardware
- Local network connectivity

## Default Ports

| Service | Port |
|---------|------|
| Titcoin Core RPC | 8538 |
| Stratum Bridge | 3334 |

These are the default ports used by this project and may be customized.

## Quick Start - Windows

1. Install Python.
2. Install and synchronize Titcoin Core.
3. Download or clone this repository.
4. Configure Titcoin Core for local RPC access.
5. Open PowerShell inside the repository directory.
6. Copy the example configuration:

```powershell
Copy-Item pool.conf.example pool.conf
```

7. Edit the configuration:

```powershell
notepad pool.conf
```

8. Enter your RPC username, RPC password and Titcoin wallet address.
9. Configure the Stratum listening address.
10. Start the bridge:

```powershell
python stratum_server.py pool.conf
```

## Titcoin Core Configuration

Example titcoin.conf settings:

```ini
server=1
listen=1
rpcbind=127.0.0.1
rpcallowip=127.0.0.1
rpcport=8538
rpcuser=CHANGE_THIS_USERNAME
rpcpassword=CHANGE_THIS_PASSWORD
```

Replace the example credentials with your own secure credentials.

Restart Titcoin Core after changing its configuration.

## Miner Configuration

Example settings for a miner connecting over your local network:

| Setting | Example |
|---------|---------|
| Pool URL | stratum+tcp://192.168.1.100:3334 |
| Worker | YOUR_TITCOIN_ADDRESS.worker1 |
| Password | x |

Replace the example IP address with the local IP address of the computer running your Stratum Bridge.

The default example configuration binds to localhost for security. To connect external mining devices, change serverurl to your computer's LAN IP address and configure your firewall accordingly.

The payout address configured in pool.conf determines where solo mining rewards are directed.

## Security Recommendations

- Never expose the Titcoin RPC port to the internet.
- Do not configure router port forwarding for this private mining bridge.
- Use strong RPC credentials.
- Restrict firewall access to authorized mining devices.
- Never publish your personal pool.conf file.
- Never publish wallet files or private keys.
- Keep your operating system and mining software updated.

This project is intended for private local network operation, not as a hardened public mining pool.

## Logging

The Stratum Bridge provides console output and file logging.

Default log location:

logs/stratum.log

Logs may contain mining activity, worker identifiers, network information and block submission results.

## Documentation

- [Windows Installation Guide](INSTALL-WINDOWS.md)
- [Troubleshooting Guide](TROUBLESHOOTING.md)

## Current Limitations

- Experimental beta software
- No centralized miner accounting system
- No automated multi-user payout system
- No guarantee of mining rewards
- Hardware and firmware compatibility may vary
- Not hardened for public internet deployment

## Developer Fees

The default developer donation is 0%.

There are no mandatory developer mining fees imposed by this project.

Voluntary support is always appreciated.

## Support DIY EleKtronics

If this project helps you and you would like to support future development, consider buying me a coffee!

- Ko-fi: https://ko-fi.com/diyelektronics
- YouTube: https://www.youtube.com/@DIYELEKTRONICKITS
- GitHub: https://github.com/Diyelektronics

## Acknowledgments

- davide3011 - Original MIT-licensed Bitcoin Stratum Pool developer
- Titcoin Core developers and community
- Bitaxe developers and community
- ESP32 mining developers and community
- DIY EleKtronics subscribers and project testers
- Development assistance: ChatGPT by OpenAI

This project is adapted from an existing MIT-licensed Bitcoin Stratum V1 pool implementation.

## Disclaimer

This software is provided for educational, experimental and hobby mining purposes.

Use at your own risk. The developers are not responsible for lost mining rewards, hardware damage, security incidents or financial losses.

## License

MIT License.

See the original [LICENSE](LICENSE) file for copyright and licensing information.

## Mining Profiles

Two example configurations are included:

| Setting | Bitaxe | ESP32 |
|---|---|---|
| Example file | pool.conf.example | pool-esp32.conf.example |
| Stratum port | 3334 | 3335 |
| Starting share difficulty | 512 | 0.0001 |
| RPC port | 8538 | 8538 |
| Log directory | logs | logs-esp32 |
| Developer donation | 0% | 0% |

### Difficulty Management

This beta release uses configurable fixed share difficulty.
Automatic variable difficulty (VarDiff) is currently disabled.

Fractional share difficulty is supported by the server,
but compatibility depends on the miner firmware.

Lower share difficulty does not reduce the network difficulty
required to solve a Titcoin block.

### Network Security

Both example configurations bind to localhost by default.

To connect external mining devices, change serverurl to the
LAN IP address of your bridge computer and configure Windows
Firewall to allow only authorized mining devices.

Never expose the RPC or Stratum ports directly to the internet.

### Extranonce Improvements

- Randomized initial extranonce1 counter.
- Thread-safe extranonce allocation.
- Counter rollover protection.
- Distinct coinbase signatures for each mining profile.
- No additional Python dependencies.

### Beta Testing Status

- Original Titcoin bridge successfully discovered and submitted a block.
- Updated Python source files passed syntax validation.
- 10,000 extranonce allocations tested without duplicates.
- Extranonce counter rollover successfully tested.
- Both example configuration files passed JSON validation.

Live mining with the modified release, simultaneous operation
of both profiles, and ESP32 fractional difficulty compatibility
remain experimental and require further testing.
---

DIY EleKtronics

Building, experimenting, learning and sharing technology with the community.


