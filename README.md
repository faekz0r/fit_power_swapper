# FIT Power Stream Swapper

A Tkinter GUI application for swapping Garmin FIT cycling files' primary power data with a secondary developer field named `dev_field_0_0`.

## Features

- **Swap Mode**: Exchange primary power data with dev_field_0_0 values
- **Overwrite Mode**: Replace primary power with dev_field_0_0 values (leaving dev_field_0_0 unchanged)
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
2. Choose processing mode:
   - **Swap**: Exchange primary power ↔ dev_field_0_0
   - **Overwrite**: Copy dev_field_0_0 → primary power
3. Optionally specify an output file path
4. Click "Process" to generate the modified FIT file

### CLI

You can also use a simple CLI:

```bash
python fit_power_swapper.py input.fit [output.fit] --mode {swap,overwrite}
```

- If `output.fit` is omitted, the tool writes alongside the input file with:
  - `-swapped` suffix for **swap** mode
  - `-overwritten` suffix for **overwrite** mode

## File Requirements

- Input file must be a valid Garmin FIT file (`.fit` extension)
- File must contain `record` messages with both:
  - Primary `power` field
  - Developer field `dev_field_0_0` (field definition number 0, commonly named `Power2`)

**Important**: This tool is designed for FIT files that contain a developer field with definition number 0 (`dev_field_0_0`). These are typically created by cycling computers or power meters that record secondary power data (e.g., from a second power source, sensor, or calculated power values).

If your FIT file doesn't contain a `dev_field_0_0` developer field, the tool will report that no suitable records were found. Regular FIT files from standard cycling computers usually don't have this field.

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
