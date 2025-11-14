#!/usr/bin/env python3
"""
Tkinter utility for swapping Garmin FIT primary power data with a secondary
developer field named ``Power2``.

Usage
-----
Run this module directly to open the GUI::

    python fit_power_swapper.py

Select a FIT file, choose whether to swap the primary ``power`` field with
``Power2`` or overwrite it, then optionally pick an explicit output path. If no
output path is provided, the tool saves alongside the original file with a
``-swapped`` suffix.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Optional

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from fit_tool.fit_file import FitFile
from fit_tool.data_message import DataMessage
from fit_tool.field import Field
from fit_tool.developer_field import DeveloperField


LOGGER = logging.getLogger(__name__)

MODE_SWAP = "swap"
MODE_OVERWRITE = "overwrite"
VALID_MODES = {MODE_SWAP, MODE_OVERWRITE}


@dataclass
class ProcessingStats:
    """Summary information about an executed swap."""

    total_record_messages: int
    records_with_power2: int
    updated_records: int




def _resolve_field_by_name(message: DataMessage, target_name: str) -> Optional[Field]:
    """Return a field by name, ignoring case."""
    field = message.get_field_by_name(target_name)
    if field and field.is_valid():
        return field
    lower = target_name.lower()
    for candidate in message.fields:
        if candidate.name and candidate.name.lower() == lower and candidate.is_valid():
            return candidate
    return None


def _resolve_developer_field_by_name(message: DataMessage, target_name: str) -> Optional[DeveloperField]:
    """Return a developer field by name, ignoring case."""
    field = message.get_developer_field_by_name(target_name)
    if field and field.is_valid():
        return field
    lower = target_name.lower()
    for candidate in message.developer_fields:
        if candidate.name and candidate.name.lower() == lower and candidate.is_valid():
            return candidate
    return None


def _swap_power_in_csv(csv_path: str, mode: str) -> ProcessingStats:
    """Swap or overwrite power values in the CSV file."""
    import csv

    LOGGER.info(f"Swapping power values in CSV: {csv_path}")

    # Read the CSV
    rows = []
    with open(csv_path, 'r', newline='', encoding='utf-8') as f:
        reader = csv.reader(f)
        rows = list(reader)

    if not rows:
        raise ValueError("CSV file is empty")

    header, data_rows = rows[0], rows[1:]
    total_records = 0
    records_with_power2 = 0
    updated_records = 0

    for row in data_rows:
        if len(row) < 4 or row[0] != "Data" or row[2] != "record":
            continue

        total_records += 1
        power_idx = None
        power2_idx = None

        # Scan through field triplets: Field N, Value N, Units N
        i = 3  # Start after Type, Local Number, Message
        while i + 2 < len(row):
            field_name = row[i]
            if field_name == "power":
                power_idx = i + 1  # Value is at i+1
            elif field_name == "Power2":
                power2_idx = i + 1  # Value is at i+1
            i += 3  # Move to next field triplet

        if power_idx is not None and power2_idx is not None:
            records_with_power2 += 1

            power_value = row[power_idx]
            power2_value = row[power2_idx]

            if mode == MODE_SWAP:
                # Swap the values
                row[power_idx] = power2_value
                row[power2_idx] = power_value
            elif mode == MODE_OVERWRITE:
                # Overwrite power with Power2
                row[power_idx] = power2_value

            updated_records += 1
            LOGGER.debug(f"Updated record {updated_records}: power {power_value} -> {row[power_idx]}")

    LOGGER.info(f"CSV processing complete: {total_records} records, {records_with_power2} with Power2, {updated_records} updated")

    # Write back the modified CSV
    with open(csv_path, 'w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow(header)
        for row in data_rows:
            writer.writerow(row)

    return ProcessingStats(
        total_record_messages=total_records,
        records_with_power2=records_with_power2,
        updated_records=updated_records,
    )


def _resolve_developer_field_by_number(message: DataMessage, field_id: int) -> Optional[DeveloperField]:
    """Return a developer field by field definition number."""
    for candidate in message.developer_fields:
        if candidate.field_id == field_id and candidate.is_valid():
            return candidate
    return None


def _decode_dev_field_0_0(encoded_bytes):
    """Decode dev_field_0_0 values from pairs of bytes to 16-bit values.

    dev_field_0_0 stores power values as little-endian byte pairs.
    Example: [64, 1, 134, 1] -> [320, 390]

    If there's an odd number of bytes, the last byte is treated as a
    single byte with high byte = 0.
    """
    values = []
    # Process bytes in pairs, but handle odd counts
    for i in range(0, len(encoded_bytes), 2):
        low_byte = encoded_bytes[i]
        high_byte = encoded_bytes[i + 1] if i + 1 < len(encoded_bytes) else 0
        # Combine as little-endian: low_byte + (high_byte << 8)
        power_value = low_byte + (high_byte << 8)
        LOGGER.debug(f"dev_field_0_0 decode: bytes [{i}]:{low_byte}, [{i+1}]:{high_byte} -> {power_value}")
        values.append(power_value)
    return values


def _encode_dev_field_0_0_value(field, index, power_value):
    """Encode a 16-bit power value back into dev_field_0_0 as two bytes.

    Splits the 16-bit value into low and high bytes (little-endian).
    """
    low_byte = power_value & 0xFF
    high_byte = (power_value >> 8) & 0xFF

    # Write the two bytes into consecutive positions in the encoded_values
    byte_index = index * 2
    if byte_index < len(field.encoded_values):
        field.encoded_values[byte_index] = low_byte
    if byte_index + 1 < len(field.encoded_values):
        field.encoded_values[byte_index + 1] = high_byte


def _swap_or_overwrite_fields(primary: Field, secondary: DeveloperField, mode: str) -> bool:
    """Apply the requested mode to a single primary/secondary pair.

    Important nuance for developer fields like ``dev_field_0_0``:
    some devices embed incorrect scale/offset metadata for these fields,
    so using decoded values (``get_values()``) can yield nonsense such as
    -127 W for perfectly valid data. Other tools (e.g. Garmin Connect,
    [compare-the-watts.com](https://compare-the-watts.com/)) appear to treat the
    *raw* encoded developer values as watts.

    For dev_field_0_0 specifically, the encoded_values contain pairs of bytes
    that must be combined into 16-bit values (little-endian).

    Returns True when the primary field is modified.
    """
    primary_raw = list(primary.encoded_values)

    # Special handling for dev_field_0_0 which uses multi-byte encoding
    if secondary.field_id == 0:  # dev_field_0_0
        LOGGER.debug(f"Using special decoding for dev_field_0_0 with field_id {secondary.field_id}")
        secondary_values = _decode_dev_field_0_0(secondary.encoded_values)
        LOGGER.debug(f"Decoded values: {secondary_values[:5]}")  # Show first 5
    else:
        # For other developer fields, use raw encoded values
        LOGGER.debug(f"Using standard decoding for field with field_id {secondary.field_id}")
        secondary_values = list(secondary.encoded_values)

    # Protect against mismatch by matching value counts.
    max_length = max(len(primary_raw), len(secondary_values))
    changed = False

    for index in range(max_length):
        p_raw = primary_raw[index] if index < len(primary_raw) else None
        s_value = secondary_values[index] if index < len(secondary_values) else None

        # No secondary value at this index
        if s_value is None:
            continue

        # For dev_field_0_0, s_value is already the decoded 16-bit power value
        # For other fields, s_value is the raw encoded value
        if secondary.field_id == 0:
            s_raw = s_value  # Already decoded to 16-bit
        else:
            s_raw = s_value  # Raw encoded value

        # Skip explicit invalid raw sentinel for the developer field, if present
        # For dev_field_0_0, we've already decoded to 16-bit, so use primary field's validation
        if secondary.field_id == 0:
            # For dev_field_0_0, s_raw is already decoded to 16-bit, validate against primary field type
            if primary.base_type and not primary.base_type.is_valid(s_raw):
                LOGGER.debug(
                    "Skipping dev_field_0_0 decoded value at index %s: %s not valid for primary type %s "
                    "(range [%s, %s])",
                    index,
                    s_raw,
                    primary.base_type.name,
                    primary.base_type.min,
                    primary.base_type.max,
                )
                continue
        else:
            # For other fields, use the original validation logic
            if secondary.base_type and s_raw == secondary.base_type.invalid_raw_value():
                LOGGER.debug(
                    "Skipping developer field encoded sentinel at index %s: raw=%s", index, s_raw
                )
                continue

            # Ensure the encoded value is valid for the primary field's base type
            if primary.base_type and not primary.base_type.is_valid(s_raw):
                LOGGER.debug(
                    "Skipping developer field encoded value at index %s: raw=%s not valid for primary type %s "
                    "(range [%s, %s])",
                    index,
                    s_raw,
                    primary.base_type.name,
                    primary.base_type.min,
                    primary.base_type.max,
                )
                continue

        if mode == MODE_SWAP:
            # Swap: set primary to secondary value, and update secondary with original primary value
            primary.set_value(index, s_raw)
            if p_raw is not None:
                if secondary.field_id == 0:
                    # For dev_field_0_0, we need to encode the 16-bit value back to bytes
                    _encode_dev_field_0_0_value(secondary, index, p_raw)
                else:
                    # For other fields, set the encoded value directly
                    try:
                        secondary.set_encoded_value(index, p_raw)
                    except Exception as exc:  # pragma: no cover - defensive
                        LOGGER.debug(
                            "Failed to write swapped primary value back to developer field at index %s: %s",
                            index,
                            exc,
                        )
            changed = True
        elif mode == MODE_OVERWRITE:
            # Only update when there is an actual change in raw encoding
            if p_raw != s_raw:
                primary.set_value(index, s_raw)
                changed = True
        else:
            raise ValueError(f"Unsupported mode '{mode}'")

    return changed


def swap_power_streams(fit_file: FitFile, mode: str) -> ProcessingStats:
    """Mutate the provided ``FitFile`` by swapping/overwriting power fields."""
    if mode not in VALID_MODES:
        raise ValueError(f"Mode must be one of {sorted(VALID_MODES)}, got '{mode}'")

    total_record_messages = 0
    records_with_power2 = 0
    updated_records = 0

    for record in fit_file.records:
        if record.is_definition:
            continue

        message = record.message
        if not isinstance(message, DataMessage):
            continue

        if getattr(message, "name", "").lower() != "record":
            continue

        total_record_messages += 1

        primary_field = _resolve_field_by_name(message, "power")
        secondary_field = _resolve_developer_field_by_number(message, 0)  # dev_field_0_0

        if not secondary_field:
            continue

        records_with_power2 += 1

        if not primary_field:
            LOGGER.debug("Record lacks primary power; skipping.")
            continue

        try:
            if _swap_or_overwrite_fields(primary_field, secondary_field, mode):
                updated_records += 1
            else:
                LOGGER.debug(f"Record {total_record_messages}: no changes made (possibly invalid dev_field_0_0 values)")
        except Exception as exc:  # pragma: no cover - defensive logging
            LOGGER.exception("Failed to manipulate record message: %s", exc)
            raise

    if records_with_power2 == 0:
        raise ValueError(
            "No developer field 'dev_field_0_0' found in any record messages.\n\n"
            "This tool requires FIT files that contain a developer field with definition number 0.\n"
            "These are typically created by cycling computers or power meters that record\n"
            "secondary power data (e.g., from a second power source or sensor).\n\n"
            "If you have a FIT file from a different source, it may not contain the required dev_field_0_0."
        )
    if updated_records == 0:
        raise ValueError(
            f"No records updated. Found {records_with_power2} records with dev_field_0_0, "
            "but all dev_field_0_0 values were invalid (outside valid range 0-65535) or "
            "primary power fields were missing.\n\n"
            "This can happen if:\n"
            "- dev_field_0_0 contains values outside the valid power range (0-65535)\n"
            "- The dev_field_0_0 field may contain placeholder/invalid data from the device\n"
            "- Other tools may treat dev_field_0_0 as separate analysis data rather than replaceable power values"
        )

    return ProcessingStats(
        total_record_messages=total_record_messages,
        records_with_power2=records_with_power2,
        updated_records=updated_records,
    )


def derive_output_path(input_path: str, mode: str = "swap") -> str:
    """Return the default output path using a suffix based on the mode."""
    directory, file_name = os.path.split(os.path.abspath(input_path))
    stem, ext = os.path.splitext(file_name)
    ext = ext or ".fit"
    suffix = "overwritten" if mode == "overwrite" else "swapped"
    return os.path.join(directory, f"{stem}-{suffix}{ext}")


def process_fit_file(input_path: str, output_path: str, mode: str) -> ProcessingStats:
    """Process FIT file using fit-tool and our Python FIT encoder to preserve ALL data including manufacturer-specific fields."""
    try:
        from fit_tool.fit_file import FitFile
        from fit_encoder import FitEncoder, FitMessage, FitField, DeveloperField
    except ImportError as e:
        LOGGER.error(f"Required libraries not available: {e}")
        raise

    # Read and parse the FIT file with fit-tool
    try:
        fit_file = FitFile.from_file(input_path)
    except Exception as e:
        LOGGER.error(f"Failed to parse FIT file: {e}")
        raise

    # Apply power swapping logic directly to the fit-tool messages
    stats = swap_power_streams(fit_file, mode)

    if stats.updated_records == 0:
        # No changes needed, just copy the file
        import shutil
        shutil.copy2(input_path, output_path)
        return stats

    # Convert fit-tool messages to our encoder format and write
    try:
        encoder = FitEncoder(output_path)
        encoder.open()

        # Process all records in original order - definitions and data messages
        for record in fit_file.records:
            if record.is_definition:
                # Skip definition records - the encoder will create them automatically
                continue

            if record.message:
                # Use local_id from fit-tool record, defaulting to 0 if not available
                local_num = getattr(record, 'local_id', 0)
                fit_message = _convert_fit_tool_message(record.message, local_num)
                if fit_message:
                    encoder.write_message(fit_message)

        encoder.close()
        LOGGER.info(f"Successfully encoded modified FIT file: {output_path}")

    except Exception as e:
        LOGGER.error(f"Failed to encode FIT file: {e}")
        raise

    return stats




def _convert_fit_tool_message(message, local_num: int) -> Optional[FitMessage]:
    """Convert a fit-tool message to our FitMessage format."""
    try:
        from fit_encoder import FitMessage, FitField, DeveloperField, FitConstants

        # Get message name and global number
        message_name = getattr(message, 'name', 'unknown')
        # fit-tool uses ``global_id`` for the FIT global message number
        global_num = getattr(message, 'global_id', getattr(message, 'global_num', 0))

        fields = []
        developer_fields = []

        # Convert regular fields
        if hasattr(message, 'fields'):
            for field in message.fields:
                field_name = getattr(field, 'name', '')
                # fit-tool field objects expose ``field_id`` as the numeric field id
                field_num = getattr(field, 'field_id', getattr(field, 'num', 0))
                # Preserve the raw on-disk encoding so we don't lose any information
                encoded_values = getattr(field, 'encoded_values', None)
                base_type_obj = field.get_base_type() if hasattr(field, 'get_base_type') else None

                # Skip fields that have no data at all (no encoded bytes and no value);
                # this matches the Garmin encoder behaviour of omitting null fields.
                has_encoded = isinstance(encoded_values, (list, bytes, bytearray)) and len(encoded_values) > 0
                raw_value = field.get_value() if hasattr(field, "get_value") else None
                if not has_encoded and raw_value is None:
                    continue

                # Convert field type to base type constant
                base_type = _fit_tool_type_to_base_type(base_type_obj)

                # For most messages we want the raw encoded values, but for special
                # meta-messages we prefer decoded values so tracking logic works.
                if message_name in ("developer_data_id", "field_description"):
                    field_value = raw_value if raw_value is not None else encoded_values
                else:
                    field_value = encoded_values if has_encoded else raw_value

                fit_field = FitField(
                    num=field_num,
                    name=field_name,
                    value=field_value,
                    base_type=base_type
                )
                fields.append(fit_field)

        # Convert developer fields
        if hasattr(message, 'developer_fields'):
            for dev_field in message.developer_fields:
                field_num = getattr(dev_field, 'field_id', 0)  # fit-tool uses field_id
                field_name = getattr(dev_field, 'name', '')
                encoded_values = getattr(dev_field, 'encoded_values', None)
                base_type_obj = dev_field.get_base_type() if hasattr(dev_field, 'get_base_type') else None
                dev_data_index = getattr(dev_field, 'developer_data_index', 0)

                has_encoded = isinstance(encoded_values, (list, bytes, bytearray)) and len(encoded_values) > 0
                if not has_encoded:
                    continue

                base_type = _fit_tool_type_to_base_type(base_type_obj)

                field_value = encoded_values

                developer_field = DeveloperField(
                    num=field_num,
                    name=field_name,
                    value=field_value,
                    base_type=base_type,
                    developer_data_index=dev_data_index
                )
                developer_fields.append(developer_field)

        return FitMessage(message_name, global_num, local_num, fields, developer_fields)

    except Exception as e:
        LOGGER.warning(f"Failed to convert message {getattr(message, 'name', 'unknown')}: {e}")
        return None


def _fit_tool_type_to_base_type(fit_tool_type) -> int:
    """Convert fit-tool field type to FIT base type constant."""
    from fit_encoder import FitConstants

    if fit_tool_type is None:
        return FitConstants.BASE_TYPE_UINT8

    # fit-tool base types are an Enum with a ``name`` such as 'UINT16', 'SINT8', etc.
    type_name = getattr(fit_tool_type, 'name', None) or str(fit_tool_type)
    type_name = type_name.upper()

    mapping = {
        'ENUM': FitConstants.BASE_TYPE_ENUM,
        'SINT8': FitConstants.BASE_TYPE_SINT8,
        'UINT8': FitConstants.BASE_TYPE_UINT8,
        'SINT16': FitConstants.BASE_TYPE_SINT16,
        'UINT16': FitConstants.BASE_TYPE_UINT16,
        'SINT32': FitConstants.BASE_TYPE_SINT32,
        'UINT32': FitConstants.BASE_TYPE_UINT32,
        'STRING': FitConstants.BASE_TYPE_STRING,
        'FLOAT32': FitConstants.BASE_TYPE_FLOAT32,
        'FLOAT64': FitConstants.BASE_TYPE_FLOAT64,
        'UINT8Z': FitConstants.BASE_TYPE_UINT8Z,
        'UINT16Z': FitConstants.BASE_TYPE_UINT16Z,
        'UINT32Z': FitConstants.BASE_TYPE_UINT32Z,
        'BYTE': FitConstants.BASE_TYPE_BYTE,
        'SINT64': FitConstants.BASE_TYPE_SINT64,
        'UINT64': FitConstants.BASE_TYPE_UINT64,
        'UINT64Z': FitConstants.BASE_TYPE_UINT64Z,
    }

    # If there is an exact mapping, use it
    if type_name in mapping:
        return mapping[type_name]

    # Default to UINT8 if we can't determine the type precisely
    return FitConstants.BASE_TYPE_UINT8


class FitPowerSwapperApp:
    """Tkinter front-end for the FIT power swapper."""

    def __init__(self, root: Optional[tk.Tk] = None):
        self.root = root or tk.Tk()
        self.root.title("FIT Power Stream Swapper")

        self.input_path_var = tk.StringVar()
        self.output_path_var = tk.StringVar()
        self.mode_var = tk.StringVar(value=MODE_SWAP)
        self.status_var = tk.StringVar()

        self._build_ui()

    def _build_ui(self) -> None:
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=1)

        style = ttk.Style(self.root)
        style.configure("Small.TLabel", font=("TkDefaultFont", 9))

        main_frame = ttk.Frame(self.root, padding=16)
        main_frame.grid(row=0, column=0, sticky="nsew")
        main_frame.columnconfigure(1, weight=1)

        # Input file selection
        ttk.Label(main_frame, text="Source FIT file:").grid(row=0, column=0, sticky="w")
        input_entry = ttk.Entry(main_frame, textvariable=self.input_path_var, width=50)
        input_entry.grid(row=0, column=1, sticky="ew", padx=(8, 8))
        ttk.Button(main_frame, text="Browse...", command=self._select_input).grid(row=0, column=2, sticky="ew")

        # Mode selection
        mode_frame = ttk.LabelFrame(main_frame, text="Primary power handling", padding=(12, 8))
        mode_frame.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(12, 0))
        mode_frame.columnconfigure(0, weight=1)
        ttk.Radiobutton(
            mode_frame,
            text="Swap primary power with dev_field_0_0",
            variable=self.mode_var,
            value=MODE_SWAP,
        ).grid(row=0, column=0, sticky="w")
        ttk.Radiobutton(
            mode_frame,
            text="Overwrite primary power with dev_field_0_0",
            variable=self.mode_var,
            value=MODE_OVERWRITE,
        ).grid(row=1, column=0, sticky="w", pady=(4, 0))

        # Output file selection
        ttk.Label(main_frame, text="Output file (optional):").grid(row=2, column=0, sticky="w", pady=(12, 0))
        output_entry = ttk.Entry(main_frame, textvariable=self.output_path_var, width=50)
        output_entry.grid(row=2, column=1, sticky="ew", padx=(8, 8), pady=(12, 0))
        ttk.Button(main_frame, text="Save As...", command=self._select_output).grid(
            row=2, column=2, sticky="ew", pady=(12, 0)
        )

        ttk.Label(
            main_frame,
            text="Leave blank to save alongside the input file with a '-swapped' suffix.",
            style="Small.TLabel",
        ).grid(row=3, column=0, columnspan=3, sticky="w", pady=(4, 0))

        # Status line
        status_label = ttk.Label(main_frame, textvariable=self.status_var, foreground="gray")
        status_label.grid(row=4, column=0, columnspan=3, sticky="w", pady=(12, 0))

        # Action buttons
        button_frame = ttk.Frame(main_frame)
        button_frame.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(16, 0))
        button_frame.columnconfigure(0, weight=1)
        button_frame.columnconfigure(1, weight=0)

        ttk.Button(button_frame, text="Process", command=self._process).grid(row=0, column=0, sticky="w")
        ttk.Button(button_frame, text="Quit", command=self.root.destroy).grid(row=0, column=1, sticky="e", padx=(8, 0))

    def _select_input(self) -> None:
        file_path = filedialog.askopenfilename(
            title="Select FIT file",
            filetypes=[("FIT files", "*.fit"), ("All files", "*.*")],
        )
        if file_path:
            self.input_path_var.set(file_path)
            if not self.output_path_var.get():
                self.status_var.set("")

    def _select_output(self) -> None:
        file_path = filedialog.asksaveasfilename(
            title="Save FIT file as...",
            defaultextension=".fit",
            filetypes=[("FIT files", "*.fit"), ("All files", "*.*")],
        )
        if file_path:
            self.output_path_var.set(file_path)

    def _process(self) -> None:
        input_path = self.input_path_var.get().strip()
        mode = self.mode_var.get()

        if not input_path:
            messagebox.showerror("Input required", "Please choose a FIT file to process.")
            return

        if not os.path.isfile(input_path):
            messagebox.showerror("File not found", f"The selected FIT file does not exist:\n{input_path}")
            return

        if mode not in VALID_MODES:
            messagebox.showerror("Invalid mode", "Select a valid processing mode.")
            return

        output_path = self.output_path_var.get().strip()
        if output_path:
            output_path = os.path.abspath(output_path)
        else:
            output_path = derive_output_path(input_path, mode)

        if os.path.abspath(input_path) == os.path.abspath(output_path):
            messagebox.showerror(
                "Invalid output",
                "The output file must be different from the input file.",
            )
            return

        output_directory = os.path.dirname(output_path) or os.getcwd()
        if not os.path.isdir(output_directory):
            try:
                os.makedirs(output_directory, exist_ok=True)
            except OSError as exc:  # pragma: no cover - GUI runtime safety
                messagebox.showerror("Output error", f"Unable to create output directory:\n{exc}")
                return

        if os.path.exists(output_path):
            overwrite = messagebox.askyesno(
                "Overwrite?",
                f"The output file already exists:\n{output_path}\n\nDo you want to overwrite it?",
                icon=messagebox.WARNING,
            )
            if not overwrite:
                return

        self.root.config(cursor="wait")
        self.root.update_idletasks()
        try:
            stats = process_fit_file(input_path, output_path, mode)
        except Exception as exc:  # pragma: no cover - GUI runtime safety
            LOGGER.exception("Processing failed")
            messagebox.showerror("Processing error", str(exc))
            self.status_var.set("Processing failed.")
        else:
            self.status_var.set(
                f"Updated {stats.updated_records} of {stats.total_record_messages} record messages. "
                f"Saved to {output_path}."
            )
            messagebox.showinfo(
                "Success",
                f"Power streams updated successfully.\n\n"
                f"Records updated: {stats.updated_records}\n"
                f"Records containing dev_field_0_0: {stats.records_with_power2}\n"
                f"Saved to: {output_path}",
            )
        finally:
            self.root.config(cursor="")

    def run(self) -> None:
        """Start the Tkinter mainloop."""
        self.root.mainloop()


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(
        description="Swap or overwrite power data in FIT files",
        epilog="Note: Requires FIT files with a 'dev_field_0_0' developer field (typically from devices with secondary power sensors)"
    )
    parser.add_argument("input_file", help="Input FIT file path")
    parser.add_argument("output_file", nargs="?", help="Output FIT file path (optional, defaults to input-swapped.fit or input-overwritten.fit based on mode)")
    parser.add_argument("--mode", choices=["swap", "overwrite"], default="swap",
                       help="Mode: 'swap' exchanges power with dev_field_0_0, 'overwrite' replaces power with dev_field_0_0")
    parser.add_argument("--verbose", "-v", action="store_true", help="Enable verbose logging")

    args = parser.parse_args()

    # Setup logging
    log_level = logging.DEBUG if args.verbose else logging.INFO
    logging.basicConfig(level=log_level, format='%(levelname)s: %(message)s')

    input_path = args.input_file
    mode = args.mode

    # Validate input file
    if not os.path.isfile(input_path):
        print(f"Error: Input file '{input_path}' does not exist")
        return 1

    # Determine output path
    if args.output_file:
        output_path = args.output_file
    else:
        output_path = derive_output_path(input_path, mode)

    # Check if output would overwrite input
    if os.path.abspath(input_path) == os.path.abspath(output_path):
        print(f"Error: Output file cannot be the same as input file")
        return 1

    # Create output directory if needed
    output_dir = os.path.dirname(os.path.abspath(output_path))
    os.makedirs(output_dir, exist_ok=True)

    # Check if output exists
    if os.path.exists(output_path):
        print(f"Warning: Output file '{output_path}' already exists and will be overwritten")

    try:
        print(f"Processing '{input_path}' in {mode} mode...")
        print(f"Output will be saved to: {output_path}")

        stats = process_fit_file(input_path, output_path, mode)

        print("Success!")
        print(f"  Records processed: {stats.total_record_messages}")
        print(f"  Records with dev_field_0_0: {stats.records_with_power2}")
        print(f"  Records updated: {stats.updated_records}")

        return 0

    except Exception as exc:
        print(f"Error: {exc}")
        return 1


def main_gui() -> None:
    """Launch the GUI version."""
    logging.basicConfig(level=logging.INFO)
    app = FitPowerSwapperApp()
    app.run()


if __name__ == "__main__":
    # If no arguments provided, launch GUI
    if len(os.sys.argv) == 1:
        main_gui()
    else:
        # Otherwise use CLI
        exit_code = main()
        os.sys.exit(exit_code)

