# FIT Stream Swapper

A Tkinter GUI application for swapping Garmin FIT **power** (primary vs `dev_field_0_0` / Power2) or **heart rate** (primary `heart_rate` / `heartrate` vs wrist fields such as `unknown_136`, `wrist_heart_rate`, or `WristHeartRate`).

## Features

- **Data target**: Power or heart rate
- **Swap Mode**: Exchange primary with secondary stream values
- **Overwrite Mode**: Replace primary with secondary (secondary unchanged in overwrite mode for power; same semantics for HR)
- **Flexible Output**: Choose a custom output file or use mode-specific suffixes (`-swapped` for swap mode, `-overwritten` for overwrite mode)
- **Safety Checks**: Prevents accidental overwriting and validates file existence
- **Progress Feedback**: Shows detailed statistics about processed records

## Requirements

Install dependencies with:
```bash
pip install -r requirements.txt
```

Required packages:
- `fit-tool` - for decoding FIT files
- `tkinter` - included with Python (GUI framework)

Internally, this project uses `fit-tool` for **reading** FIT files and a custom
`fit_encoder.py` implementation for **writing** fully compatible FIT files.

## Usage

### GUI

Run the GUI application:
```bash
python fit_power_swapper.py
```

### GUI Steps
1. Click "Browse..." to select a Garmin FIT file
2. Choose **Data target**: Power or Heart rate
3. Choose processing mode: **Swap** or **Overwrite**
4. Optionally specify an output file path
5. Click "Process" to generate the modified FIT file

### CLI

You can also use a simple CLI:

```bash
python fit_power_swapper.py input.fit [output.fit] --mode {swap,overwrite} [--target {power,hr}]
```

- If `output.fit` is omitted, the tool writes alongside the input file with:
  - `-swapped` suffix for **swap** mode
  - `-overwritten` suffix for **overwrite** mode

## File Requirements

**Power (`--target power`, default)**  
- `record` messages with primary `power` and developer field `dev_field_0_0` (definition number 0, often `Power2`).

**Heart rate (`--target hr`)**  
- Uses **fitdecode** (not fit-tool) to read raw `record` frames, swap bytes for **field definition 3** (primary `heart_rate`) and **136** (Garmin wrist / `unknown_136`), then rewrite the file CRC.  
- `fit-tool` often omits manufacturer fields like `unknown_136`, so HR mode must patch the file at the byte level.

If definition **136** is absent from your activity’s record layout, the tool reports that no suitable records were found.

## Output

- If no output path is provided, saves alongside input with mode-specific suffix:
  - Swap mode: `-swapped` suffix
  - Overwrite mode: `-overwritten` suffix
- Examples: 
  - `activity.fit --mode swap` → `activity-swapped.fit`
  - `activity.fit --mode overwrite` → `activity-overwritten.fit`
- Overwrites existing files only after user confirmation

## Error Handling

The application validates:
- File existence and readability
- Presence of required power fields
- Output path accessibility
- FIT file integrity

All errors are displayed in user-friendly dialogs with specific guidance.
