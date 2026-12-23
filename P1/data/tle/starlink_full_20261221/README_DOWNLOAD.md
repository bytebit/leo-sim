# Complete Starlink TLE + SATCAT download

Put the downloaded files in this folder (do not overwrite `starlink_20261221/`, which is the frozen 5,952-record prefix used by the current paper):

- `starlink.tle` — full CelesTrak `GROUP=starlink` GP/TLE file (required)
- `starlink_gp.csv` — same group in CSV, with epoch/inclination/mean motion columns (optional but useful)
- `satcat_starlink.csv` — CelesTrak SATCAT records for the Starlink group (required for active/decay status filtering)

URLs:

- TLE: https://celestrak.org/NORAD/elements/gp.php?GROUP=starlink&FORMAT=tle
- CSV: https://celestrak.org/NORAD/elements/gp.php?GROUP=starlink&FORMAT=csv
- SATCAT: https://celestrak.org/satcat/records.php?GROUP=starlink&FORMAT=CSV

PowerShell (run on the Windows machine):

```powershell
$dir = "D:\dev_projects\卫星互联网\P1\data\tle\starlink_full_20261221"
New-Item -ItemType Directory -Force -Path $dir | Out-Null
Invoke-WebRequest -Uri "https://celestrak.org/NORAD/elements/gp.php?GROUP=starlink&FORMAT=tle" -OutFile "$dir\starlink.tle"
Invoke-WebRequest -Uri "https://celestrak.org/NORAD/elements/gp.php?GROUP=starlink&FORMAT=csv" -OutFile "$dir\starlink_gp.csv"
Invoke-WebRequest -Uri "https://celestrak.org/satcat/records.php?GROUP=starlink&FORMAT=CSV" -OutFile "$dir\satcat_starlink.csv"
Get-ChildItem $dir | Select-Object Name,Length
Get-FileHash "$dir\starlink.tle" -Algorithm SHA256
```

If PowerShell is blocked, open each URL in a browser and save with the exact names above (avoid `starlink (1).tle` / `.txt`). After downloading, report the file sizes/line counts or simply say "downloaded"; the pipeline and manifest will be rebuilt from these files.
