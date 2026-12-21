# DIY EleKtronics Titcoin Stratum Bridge

## Troubleshooting Guide



Version 1.0.0-beta



This guide covers common problems encountered when installing and operating the Titcoin Stratum Bridge.



## 1. RPC Connection Refused (10061)



Possible causes:



- Titcoin Core is not running.

- RPC server is not enabled.

- Incorrect RPC port.

- Incorrect RPC binding address.

- Titcoin Core has not been restarted after configuration changes.



Verify that the RPC port is listening:



```powershell

netstat -ano | findstr :8538

```



Verify that titcoin.conf contains:



```ini

server=1

rpcbind=127.0.0.1

rpcallowip=127.0.0.1

rpcport=8538

```



## 2. HTTP 401 Unauthorized



This normally indicates an RPC authentication problem.



Verify that the RPC username and password in pool.conf match the credentials configured in Titcoin Core.



Restart Titcoin Core if its configuration has changed.



Never post your RPC credentials when requesting assistance.



## 3. Expecting Value: Line 1 Column 1



This error indicates that the bridge did not receive a valid JSON response.



Possible causes:



- Incorrect RPC credentials.

- Incorrect RPC port.

- Incorrect RPC endpoint.

- Titcoin Core is not responding correctly.

- An unexpected HTTP response.



Verify RPC connectivity and authentication before changing the Python source code.



## 4. Unable to Obtain Block Templates



Confirm that Titcoin Core is fully synchronized and connected to the network.



Open the Titcoin Core RPC console and run:



```

getblockchaininfo

getnetworkinfo

getmininginfo

```



Check for synchronization problems, missing peers and network warnings.



## 5. Miner Cannot Connect



Verify that:



- The Stratum Bridge is running.

- The miner is using the correct IP address.

- The miner is using port 3334.

- The serverurl setting uses the correct LAN IP address.

- Windows Firewall permits the authorized miner.

- Network isolation is not preventing communication.



Check the listening port:



```powershell

netstat -ano | findstr :3334

```



A server bound to 127.0.0.1 cannot accept connections from external mining devices.



## 6. Miner Connects but Does Not Hash



Possible causes:



- Incompatible miner firmware.

- Unsupported Stratum features.

- Incorrect mining difficulty.

- Network interruptions.

- Miner configuration errors.



Review both the miner dashboard and the Stratum Bridge console.



Verify that mining jobs are being distributed.



## 7. Low-Difficulty Shares Rejected



ESP32 miners produce substantially less hashrate than ASIC mining devices.



Difficulty settings suitable for Bitaxe hardware may be too high for ESP32 miners.



Review the mindiff and startdiff settings.



Use difficulty settings supported by both the bridge and your miner firmware.



A lower share difficulty does not reduce the network difficulty required to discover a valid Titcoin block.



## 8. Accepted Shares but No Mining Rewards



This is normal during solo mining.



An accepted share demonstrates that a miner has submitted work meeting its assigned share difficulty.



A mining reward requires a valid block that meets the Titcoin network difficulty and is accepted by the network.



Solo mining rewards are unpredictable and are not guaranteed.



## 9. Block Solved but Reward Not Available



Possible causes:



- Coinbase reward is immature.

- Block was rejected.

- Block became orphaned.

- Blockchain reorganization.

- Incorrect payout address.



Review the Stratum Bridge logs and Titcoin Core wallet transactions.



Confirm that the discovered block remains part of the active blockchain.



## 10. Stale or Orphaned Blocks



Possible contributing factors:



- Network latency.

- Competing miners discovering blocks.

- Delayed block propagation.

- Insufficient peer connectivity.

- Blockchain reorganizations.



Maintain a synchronized node with reliable network connectivity.



Some orphaned blocks are unavoidable.



## 11. Port Already in Use



Check which process is using port 3334:



```powershell

netstat -ano | findstr :3334

```



Identify the process using its PID:



```powershell

Get-Process -Id PROCESS_ID

```



Replace PROCESS_ID with the actual process identifier.



Do not terminate an unknown process without identifying it first.



## 12. Review Stratum Logs



Default log location:



logs/stratum.log



Display the last 30 lines:



```powershell

Get-Content .\\logs\\stratum.log -Tail 30

```



Monitor the log continuously:



```powershell

Get-Content .\\logs\\stratum.log -Tail 30 -Wait

```



Press Ctrl+C to stop monitoring.



## 13. Validate the Configuration File



Check the JSON configuration syntax:



```powershell

python -m json.tool pool.conf > $null

```



If Python reports an error, review the configuration for missing commas, quotation marks or brackets.



## 14. Validate Python Source Files



```powershell

python -m py_compile bitcoin_utils.py job_manager.py stratum_server.py

```



This checks Python syntax but does not guarantee correct runtime behavior.



## 15. Requesting Support



When requesting assistance, include:



- Windows version

- Python version

- Titcoin Core version

- Miner model

- Miner firmware version

- Relevant error messages

- Relevant Stratum Bridge log entries



Remove all passwords, private keys, sensitive network information and personal identifiers before sharing.



## Support and Consultation



DIY EleKtronics is available for project questions and consultation.



YouTube:

https://www.youtube.com/@DIYELEKTRONICKITS



Ko-fi:

https://ko-fi.com/diyelektronics



GitHub:

https://github.com/Diyelektronics



## Disclaimer



This project is experimental beta software.



Use at your own risk.



Development assistance: ChatGPT by OpenAI.



