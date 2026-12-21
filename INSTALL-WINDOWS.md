# DIY EleKtronics Titcoin Stratum Bridge

## Windows Installation Guide



Version 1.0.0-beta



This guide explains how to configure your own private Titcoin solo mining pool using Windows, Titcoin Core and the DIY EleKtronics Stratum Bridge.



## 1. System Requirements



- Windows 10 or Windows 11

- Python 3.10 or newer

- Titcoin Core wallet

- Sufficient blockchain storage space

- Stable internet connection

- Compatible SHA-256d mining hardware



A dedicated mining computer is recommended but not required.



## 2. Install Python



Download Python from:



https://www.python.org/downloads/



During installation, select:



Add Python to PATH



Open PowerShell and verify the installation:



```powershell

python --version

```



## 3. Install Titcoin Core



Download Titcoin Core from a trusted project source.



Install and launch the wallet.



Allow the blockchain to fully synchronize before attempting to mine.



Back up your wallet and store the backup securely.



## 4. Configure Titcoin Core



Close Titcoin Core before editing its configuration.



The default Windows configuration directory is normally:



%APPDATA%\\Titcoin



If you use a custom data directory, locate the configuration file inside that directory instead.



Create or edit titcoin.conf using the following settings:



```ini

server=1

listen=1

rpcbind=127.0.0.1

rpcallowip=127.0.0.1

rpcport=8538

rpcuser=YOUR_RPC_USERNAME

rpcpassword=YOUR_SECURE_RPC_PASSWORD

```



Replace the example username and password with your own credentials.



Save the file and restart Titcoin Core.



Verify that the RPC port is listening:



```powershell

netstat -ano | findstr :8538

```



## 5. Download the Stratum Bridge



Download the repository from:



https://github.com/Diyelektronics/Titcoin-Stratum-Bridge



Extract the files into a directory of your choice.



Example:



D:\Titcoin\Stratum-Bridge



Open PowerShell and navigate to that directory:



```powershell

cd "D:\Titcoin\Stratum-Bridge"

```



## 6. Configure the Stratum Bridge



Create your personal configuration file:



```powershell

Copy-Item pool.conf.example pool.conf

```



Open the configuration:



```powershell

notepad pool.conf

```



Configure the following settings:



- RPC address: 127.0.0.1:8538

- RPC username

- RPC password

- Titcoin payout wallet address

- Stratum listening address

- Mining difficulty settings



The RPC credentials must match your Titcoin Core configuration.



Never share your personal pool.conf file.



## 7. Configure Local Network Access



Find your computer's local IPv4 address:



```powershell

ipconfig

```



For example, if your computer's IP address is 192.168.1.100, configure serverurl in pool.conf as follows:



```json

"serverurl": ["192.168.1.100:3334"]

```



Use your actual local IP address.



Keep Titcoin Core RPC bound to localhost.



## 8. Configure Windows Firewall



Open PowerShell as Administrator.



The following example permits a mining device with IP address 192.168.1.45 to connect to the bridge:



```powershell

New-NetFirewallRule -DisplayName "Titcoin Stratum - Authorized Miner" -Direction Inbound -Protocol TCP -LocalPort 3334 -RemoteAddress 192.168.1.45 -Profile Public -Action Allow

```



Replace the example IP address with your miner's actual IP address.



Repeat for additional authorized mining devices.



Do not forward port 3334 through your internet router.



## 9. Start the Stratum Bridge



Ensure Titcoin Core is running and fully synchronized.



From the Stratum Bridge directory, run:



```powershell

python stratum_server.py pool.conf

```



The console should display mining job information and indicate that the Stratum server is listening.



Keep the PowerShell window open while mining.



## 10. Configure Your Mining Hardware



Example miner configuration:



Pool URL: stratum+tcp://192.168.1.100:3334



Worker: YOUR_TITCOIN_ADDRESS.worker1



Password: x



Some mining firmware requires the hostname and port to be entered separately.



Hostname: 192.168.1.100



Port: 3334



Replace the example IP address and wallet address with your own information.



## 11. Verify Mining Operation



Watch the Stratum Bridge console for:



- Miner connected

- Miner subscribed

- Miner authorized

- New mining jobs

- Accepted shares



An accepted share does not necessarily mean that a Titcoin block has been discovered.



When a valid network-difficulty block is discovered, the bridge attempts to submit it to Titcoin Core.



Check your wallet and blockchain status to verify block acceptance and reward maturity.



## 12. Stop the Stratum Bridge



Press Ctrl+C inside the Stratum Bridge PowerShell window.



Close Titcoin Core normally when necessary.



## Security Recommendations



- Never expose RPC ports to the internet.

- Restrict firewall access to authorized miners.

- Use strong RPC credentials.

- Maintain secure wallet backups.

- Never share private keys.

- Do not publish personal configuration files.

- Keep your software updated.



## Support and Consultation



DIY EleKtronics is available for project questions and consultation.



YouTube:

https://www.youtube.com/@DIYELEKTRONICKITS



Ko-fi:

https://ko-fi.com/diyelektronics



GitHub:

https://github.com/Diyelektronics



## Disclaimer



This is experimental beta software intended for educational and hobby mining purposes.



Mining rewards are not guaranteed.



Development assistance: ChatGPT by OpenAI.



