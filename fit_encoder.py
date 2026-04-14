#!/usr/bin/env python3
"""
Python implementation of Garmin FIT file encoding.
Based on the Java FileEncoder from Garmin FIT SDK.
"""

import struct
import io
from typing import List, Dict, Any, Optional, BinaryIO
from dataclasses import dataclass


class CRC16:
    """CRC16 calculator for FIT files."""

    crc16_table = [
        0x0000, 0xCC01, 0xD801, 0x1400, 0xF001, 0x3C00, 0x2800, 0xE401,
        0xA001, 0x6C00, 0x7800, 0xB401, 0x5000, 0x9C01, 0x8801, 0x4400
    ]

    def __init__(self):
        self.crc = 0

    def reset(self):
        self.crc = 0

    def update(self, b: int):
        """Update CRC with a single byte."""
        # compute checksum of lower four bits of byte
        tmp = self.crc16_table[self.crc & 0x0F]
        self.crc = (self.crc >> 4) & 0x0FFF
        self.crc = self.crc ^ tmp ^ self.crc16_table[b & 0x0F]

        # now compute checksum of upper four bits of byte
        tmp = self.crc16_table[self.crc & 0x0F]
        self.crc = (self.crc >> 4) & 0x0FFF
        self.crc = self.crc ^ tmp ^ self.crc16_table[(b >> 4) & 0x0F]

    def update_bytes(self, data: bytes):
        """Update CRC with multiple bytes."""
        for byte in data:
            self.update(byte)

    def get_value(self) -> int:
        return self.crc


class FitConstants:
    """FIT protocol constants."""

    FILE_HDR_SIZE = 14
    PROFILE_VERSION = 21710  # 21.171.0
    PROTOCOL_VERSION = 32    # Version 2.0
    HDR_TYPE_MASK = 0x0F
    MAX_LOCAL_MESGS = HDR_TYPE_MASK + 1

    # Base types
    BASE_TYPE_ENUM = 0x00
    BASE_TYPE_SINT8 = 0x01
    BASE_TYPE_UINT8 = 0x02
    BASE_TYPE_SINT16 = 0x83
    BASE_TYPE_UINT16 = 0x84
    BASE_TYPE_SINT32 = 0x85
    BASE_TYPE_UINT32 = 0x86
    BASE_TYPE_STRING = 0x07
    BASE_TYPE_FLOAT32 = 0x88
    BASE_TYPE_FLOAT64 = 0x89
    BASE_TYPE_UINT8Z = 0x0A
    BASE_TYPE_UINT16Z = 0x8B
    BASE_TYPE_UINT32Z = 0x8C
    BASE_TYPE_BYTE = 0x0D
    BASE_TYPE_SINT64 = 0x8E
    BASE_TYPE_UINT64 = 0x8F
    BASE_TYPE_UINT64Z = 0x90

    # Invalid values
    ENUM_INVALID = 0xFF
    SINT8_INVALID = 0x7F
    UINT8_INVALID = 0xFF
    UINT8Z_INVALID = 0x00
    SINT16_INVALID = 0x7FFF
    UINT16_INVALID = 0xFFFF
    UINT16Z_INVALID = 0x0000
    SINT32_INVALID = 0x7FFFFFFF
    UINT32_INVALID = 0xFFFFFFFF
    UINT32Z_INVALID = 0x00000000
    SINT64_INVALID = 0x7FFFFFFFFFFFFFFF
    UINT64_INVALID = 0xFFFFFFFFFFFFFFFF
    UINT64Z_INVALID = 0x0000000000000000
    FLOAT32_INVALID = float('nan')
    FLOAT64_INVALID = float('nan')

    # Base type sizes
    base_type_sizes = {
        BASE_TYPE_ENUM: 1,
        BASE_TYPE_SINT8: 1,
        BASE_TYPE_UINT8: 1,
        BASE_TYPE_SINT16: 2,
        BASE_TYPE_UINT16: 2,
        BASE_TYPE_SINT32: 4,
        BASE_TYPE_UINT32: 4,
        BASE_TYPE_STRING: 1,
        BASE_TYPE_FLOAT32: 4,
        BASE_TYPE_FLOAT64: 8,
        BASE_TYPE_UINT8Z: 1,
        BASE_TYPE_UINT16Z: 2,
        BASE_TYPE_UINT32Z: 4,
        BASE_TYPE_BYTE: 1,
        BASE_TYPE_SINT64: 8,
        BASE_TYPE_UINT64: 8,
        BASE_TYPE_UINT64Z: 8,
    }


@dataclass
class FieldDefinition:
    """Field definition for FIT messages."""
    num: int
    size: int
    base_type: int


@dataclass
class DeveloperFieldDefinition:
    """Developer field definition."""
    num: int
    size: int
    base_type: int
    developer_data_index: int


@dataclass
class MessageDefinition:
    """Message definition containing field definitions."""
    local_num: int
    global_num: int
    fields: List[FieldDefinition]
    developer_fields: List[DeveloperFieldDefinition]

    def supports(self, message) -> bool:
        """Check if this definition supports the given message."""
        # Check if the message has the same global number and field structure
        if message.global_num != self.global_num:
            return False

        # Check field count
        if len(message.fields) != len(self.fields):
            return False

        # Check developer field count
        if len(message.developer_fields) != len(self.developer_fields):
            return False

        # For simplicity, assume it supports if the counts match
        # In a full implementation, we'd check field definitions match
        return True


@dataclass
class FitField:
    """A FIT field with its value."""
    num: int
    name: str
    value: Any
    base_type: int

    def get_encoded_bytes(self) -> bytes:
        """Get the encoded bytes for this field's value."""
        if self.value is None:
            return self._get_invalid_bytes()

        bt = self.base_type

        # Strings are handled specially
        if bt == FitConstants.BASE_TYPE_STRING:
            if isinstance(self.value, str):
                return self.value.encode("utf-8") + b"\x00"
            if isinstance(self.value, (bytes, bytearray)):
                return bytes(self.value)
            if isinstance(self.value, list):
                if not self.value:
                    return b"\x00"
                # fit-tool uses lists for string fields; elements may be bytes,
                # ints, or already-decoded Python strings.  For string elements
                # we join them with NUL separators as per FIT string array
                # semantics, otherwise we treat them as raw byte values.
                if isinstance(self.value[0], str):
                    joined = "\x00".join(self.value)
                    return joined.encode("utf-8") + b"\x00"
                # Treat as sequence of byte values
                return bytes(int(v) & 0xFF for v in self.value)
            # Fallback to a single NUL
            return b"\x00"

        # If value is a Python string but the base type isn't flagged as STRING,
        # fall back to UTF-8 encoding so we don't crash on unexpected metadata.
        if isinstance(self.value, str):
            return self.value.encode("utf-8")

        # Raw byte buffers are passed through as-is for non-string types
        if isinstance(self.value, (bytes, bytearray)):
            return bytes(self.value)

        # Normalise to a list so we support FIT array-valued fields
        values = self.value if isinstance(self.value, list) else [self.value]

        out = bytearray()
        for v in values:
            # 1-byte unsigned types and enums
            if bt in (
                FitConstants.BASE_TYPE_UINT8,
                FitConstants.BASE_TYPE_UINT8Z,
                FitConstants.BASE_TYPE_ENUM,
                FitConstants.BASE_TYPE_BYTE,
            ):
                out.extend(struct.pack("<B", int(v) & 0xFF))
            # 1-byte signed
            elif bt == FitConstants.BASE_TYPE_SINT8:
                out.extend(struct.pack("<b", int(v)))
            # 2-byte unsigned
            elif bt in (
                FitConstants.BASE_TYPE_UINT16,
                FitConstants.BASE_TYPE_UINT16Z,
            ):
                out.extend(struct.pack("<H", int(v) & 0xFFFF))
            # 2-byte signed
            elif bt == FitConstants.BASE_TYPE_SINT16:
                out.extend(struct.pack("<h", int(v)))
            # 4-byte unsigned
            elif bt in (
                FitConstants.BASE_TYPE_UINT32,
                FitConstants.BASE_TYPE_UINT32Z,
            ):
                out.extend(struct.pack("<I", int(v) & 0xFFFFFFFF))
            # 4-byte signed
            elif bt == FitConstants.BASE_TYPE_SINT32:
                out.extend(struct.pack("<i", int(v)))
            # 8-byte signed
            elif bt == FitConstants.BASE_TYPE_SINT64:
                out.extend(struct.pack("<q", int(v)))
            # 8-byte unsigned
            elif bt in (
                FitConstants.BASE_TYPE_UINT64,
                FitConstants.BASE_TYPE_UINT64Z,
            ):
                out.extend(struct.pack("<Q", int(v)))
            # 4-byte float
            elif bt == FitConstants.BASE_TYPE_FLOAT32:
                out.extend(struct.pack("<f", float(v)))
            # 8-byte float
            elif bt == FitConstants.BASE_TYPE_FLOAT64:
                out.extend(struct.pack("<d", float(v)))
            else:
                # Fallback: best-effort single byte
                out.extend(struct.pack("<B", int(v) & 0xFF))

        return bytes(out)

    def _get_invalid_bytes(self) -> bytes:
        """Get the invalid value bytes for this field type."""
        base_type = self.base_type & 0x7F

        if base_type == FitConstants.BASE_TYPE_UINT16:
            return struct.pack('<H', FitConstants.UINT16_INVALID)
        elif base_type == FitConstants.BASE_TYPE_SINT16:
            return struct.pack('<h', FitConstants.SINT16_INVALID)
        elif base_type == FitConstants.BASE_TYPE_UINT8:
            return bytes([FitConstants.UINT8_INVALID])
        elif base_type == FitConstants.BASE_TYPE_SINT8:
            return bytes([FitConstants.SINT8_INVALID])
        elif base_type == FitConstants.BASE_TYPE_UINT32:
            return struct.pack('<I', FitConstants.UINT32_INVALID)
        elif base_type == FitConstants.BASE_TYPE_SINT32:
            return struct.pack('<i', FitConstants.SINT32_INVALID)
        elif base_type == FitConstants.BASE_TYPE_FLOAT32:
            return struct.pack('<f', FitConstants.FLOAT32_INVALID)
        elif base_type == FitConstants.BASE_TYPE_STRING:
            return b'\x00'
        else:
            return b'\x00'  # Default invalid value


@dataclass
class DeveloperField:
    """A developer field with its value."""
    num: int
    name: str
    value: Any  # raw encoded value(s), matching FIT base type semantics
    base_type: int  # FIT base type id from FitConstants
    developer_data_index: int

    def get_encoded_bytes(self) -> bytes:
        """Get the encoded bytes for this developer field's value.

        We treat developer fields on the wire just like normal FIT fields:
        - numeric values are encoded according to ``base_type``
        - lists represent array-valued fields
        - raw ``bytes`` values are passed through as-is
        """
        # Raw byte buffers are passed through unchanged
        if isinstance(self.value, (bytes, bytearray)):
            return bytes(self.value)

        bt = self.base_type

        # Strings: mirror FitField string handling
        if bt == FitConstants.BASE_TYPE_STRING:
            if isinstance(self.value, str):
                return self.value.encode("utf-8") + b"\x00"
            if isinstance(self.value, (bytes, bytearray)):
                return bytes(self.value)
            if isinstance(self.value, list):
                if not self.value:
                    return b"\x00"
                if isinstance(self.value[0], str):
                    joined = "\x00".join(self.value)
                    return joined.encode("utf-8") + b"\x00"
                return bytes(int(v) & 0xFF for v in self.value)
            return b"\x00"

        # Normalise to a list of numeric encoded values
        if isinstance(self.value, list):
            values = self.value
        else:
            values = [self.value]

        out = bytearray()
        for v in values:
            # 1‑byte unsigned types and enums
            if bt in (
                FitConstants.BASE_TYPE_UINT8,
                FitConstants.BASE_TYPE_UINT8Z,
                FitConstants.BASE_TYPE_ENUM,
                FitConstants.BASE_TYPE_BYTE,
            ):
                out.extend(struct.pack("<B", int(v) & 0xFF))
            # 1‑byte signed
            elif bt == FitConstants.BASE_TYPE_SINT8:
                out.extend(struct.pack("<b", int(v)))
            # 2‑byte unsigned
            elif bt in (
                FitConstants.BASE_TYPE_UINT16,
                FitConstants.BASE_TYPE_UINT16Z,
            ):
                out.extend(struct.pack("<H", int(v) & 0xFFFF))
            # 2‑byte signed
            elif bt == FitConstants.BASE_TYPE_SINT16:
                out.extend(struct.pack("<h", int(v)))
            # 4‑byte unsigned
            elif bt in (
                FitConstants.BASE_TYPE_UINT32,
                FitConstants.BASE_TYPE_UINT32Z,
            ):
                out.extend(struct.pack("<I", int(v) & 0xFFFFFFFF))
            # 4‑byte signed
            elif bt == FitConstants.BASE_TYPE_SINT32:
                out.extend(struct.pack("<i", int(v)))
            # 8‑byte signed
            elif bt == FitConstants.BASE_TYPE_SINT64:
                out.extend(struct.pack("<q", int(v)))
            # 8‑byte unsigned
            elif bt in (
                FitConstants.BASE_TYPE_UINT64,
                FitConstants.BASE_TYPE_UINT64Z,
            ):
                out.extend(struct.pack("<Q", int(v)))
            # 4‑byte float
            elif bt == FitConstants.BASE_TYPE_FLOAT32:
                out.extend(struct.pack("<f", float(v)))
            # 8‑byte float
            elif bt == FitConstants.BASE_TYPE_FLOAT64:
                out.extend(struct.pack("<d", float(v)))
            else:
                # Fallback: best-effort single byte
                out.extend(struct.pack("<B", int(v) & 0xFF))

        return bytes(out)


@dataclass
class FitMessage:
    """A FIT message containing fields."""
    name: str
    global_num: int
    local_num: int
    fields: List[FitField]
    developer_fields: List[DeveloperField]

    def write(self, stream: BinaryIO, message_def: MessageDefinition):
        """Write this message to the stream."""
        # Write message header byte
        header_byte = self.local_num & FitConstants.HDR_TYPE_MASK
        stream.write(bytes([header_byte]))

        # Write field data in the order defined
        for field_def in message_def.fields:
            field = self._get_field(field_def.num)
            if field:
                field_bytes = field.get_encoded_bytes()
                # Ensure we write exactly the expected number of bytes
                if len(field_bytes) < field_def.size:
                    field_bytes += b'\x00' * (field_def.size - len(field_bytes))
                elif len(field_bytes) > field_def.size:
                    field_bytes = field_bytes[:field_def.size]
                stream.write(field_bytes)
            else:
                # Write invalid value for missing field
                invalid_field = FitField(field_def.num, "", None, field_def.base_type)
                invalid_bytes = invalid_field.get_encoded_bytes()
                if len(invalid_bytes) < field_def.size:
                    invalid_bytes += b'\x00' * (field_def.size - len(invalid_bytes))
                stream.write(invalid_bytes[:field_def.size])

        # Write developer field data
        for dev_field_def in message_def.developer_fields:
            dev_field = self._get_developer_field(dev_field_def.num)
            if dev_field:
                field_bytes = dev_field.get_encoded_bytes()
                # Ensure we write exactly the expected number of bytes
                if len(field_bytes) < dev_field_def.size:
                    field_bytes += b'\x00' * (dev_field_def.size - len(field_bytes))
                elif len(field_bytes) > dev_field_def.size:
                    field_bytes = field_bytes[:dev_field_def.size]
                stream.write(field_bytes)
            else:
                # Write zeros for missing developer fields
                stream.write(b'\x00' * dev_field_def.size)

    def _get_field(self, num: int) -> Optional[FitField]:
        """Get field by number."""
        for field in self.fields:
            if field.num == num:
                return field
        return None

    def _get_developer_field(self, num: int) -> Optional[DeveloperField]:
        """Get developer field by number."""
        for field in self.developer_fields:
            if field.num == num:
                return field
        return None

    def _create_definition(self) -> MessageDefinition:
        """Create a message definition for this message."""
        fields = []
        dev_fields = []

        for field in self.fields:
            size = len(field.get_encoded_bytes())
            fields.append(FieldDefinition(field.num, size, field.base_type))

        for dev_field in self.developer_fields:
            size = len(dev_field.get_encoded_bytes())
            dev_fields.append(DeveloperFieldDefinition(
                dev_field.num, size, dev_field.base_type, dev_field.developer_data_index
            ))

        return MessageDefinition(self.local_num, self.global_num, fields, dev_fields)


class FitEncoder:
    """Python implementation of Garmin FIT file encoder."""

    def __init__(self, filename: str, protocol_version: int = FitConstants.PROTOCOL_VERSION):
        self.filename = filename
        self.protocol_version = protocol_version
        self.crc = CRC16()
        self.last_message_defs = [None] * FitConstants.MAX_LOCAL_MESGS
        self.file: Optional[BinaryIO] = None
        self.developer_data_ids = {}  # Track developer data IDs
        self.field_descriptions = {}  # Track field descriptions by developer_data_index

    def open(self):
        """Open the file and write the header."""
        # Create/truncate the file
        self.file = open(self.filename, 'wb')
        self.crc.reset()

        # Write placeholder header (will be updated in close())
        header = bytearray(FitConstants.FILE_HDR_SIZE)
        self.file.write(header)

        # Start CRC calculation after header
        self.crc_stream = io.BytesIO()

    def write_message(self, message: FitMessage):
        """Write a message to the file."""
        if self.file is None:
            raise RuntimeError("File not open")

        # Handle special messages that need to be tracked
        if message.name == "developer_data_id":
            self._track_developer_data_id(message)
        elif message.name == "field_description":
            self._track_field_description(message)

        # Check if we need to write a message definition
        local_num = message.local_num
        if (self.last_message_defs[local_num] is None or
            not self.last_message_defs[local_num].supports(message)):

            # Create and write message definition
            message_def = message._create_definition()
            self._write_message_definition(message_def)

            self.last_message_defs[local_num] = message_def

        # Write the message data
        message.write(self.crc_stream, self.last_message_defs[local_num])

    def close(self):
        """Close the file and write final CRC."""
        if self.file is None:
            raise RuntimeError("File not open")

        # Get the message data
        message_data = self.crc_stream.getvalue()
        data_size = len(message_data)

        # Calculate CRC over the message data
        self.crc.update_bytes(message_data)
        final_crc = self.crc.get_value()

        # Update the file header with correct data size
        self.file.seek(0)
        header = self._create_header(data_size)
        self.file.write(header)

        # Write message data
        self.file.write(message_data)

        # Write final CRC
        self.file.write(struct.pack('<H', final_crc))

        self.file.close()
        self.file = None

    def _track_developer_data_id(self, message: FitMessage):
        """Track developer data ID messages."""
        developer_data_index = None
        application_id = []

        for field in message.fields:
            if field.name == "developer_data_index":
                developer_data_index = field.value
            elif field.name == "application_id":
                application_id = field.value

        if developer_data_index is not None:
            self.developer_data_ids[developer_data_index] = application_id

    def _track_field_description(self, message: FitMessage):
        """Track field description messages."""
        developer_data_index = None
        field_definition_number = None
        field_name = ""
        base_type = 0

        for field in message.fields:
            if field.name == "developer_data_index":
                developer_data_index = field.value
            elif field.name == "field_definition_number":
                field_definition_number = field.value
            elif field.name == "field_name":
                field_name = field.value
            elif field.name == "fit_base_type_id":
                base_type = field.value

        if developer_data_index is not None and field_definition_number is not None:
            if developer_data_index not in self.field_descriptions:
                self.field_descriptions[developer_data_index] = {}
            self.field_descriptions[developer_data_index][field_definition_number] = {
                'name': field_name,
                'base_type': base_type
            }

    def _create_header(self, data_size: int) -> bytes:
        """Create the FIT file header."""
        header = bytearray(FitConstants.FILE_HDR_SIZE)

        # Header size (14 bytes)
        header[0] = FitConstants.FILE_HDR_SIZE

        # Protocol version
        header[1] = self.protocol_version

        # Profile version (little-endian)
        header[2] = FitConstants.PROFILE_VERSION & 0xFF
        header[3] = (FitConstants.PROFILE_VERSION >> 8) & 0xFF

        # Data size (little-endian)
        header[4] = data_size & 0xFF
        header[5] = (data_size >> 8) & 0xFF
        header[6] = (data_size >> 16) & 0xFF
        header[7] = (data_size >> 24) & 0xFF

        # ".FIT" marker
        header[8:12] = b'.FIT'

        # Header CRC
        header_crc = CRC16()
        header_crc.update_bytes(header[:12])
        crc_value = header_crc.get_value()
        header[12] = crc_value & 0xFF
        header[13] = (crc_value >> 8) & 0xFF

        return bytes(header)

    def _write_message_definition(self, message_def: MessageDefinition):
        """Write a message definition to the stream."""
        # Definition header: 0x40 | local_num (definition message type)
        # If there are developer fields, also set the developer data mask (0x20)
        has_dev_fields = bool(message_def.developer_fields)
        header_byte = 0x40 | (message_def.local_num & FitConstants.HDR_TYPE_MASK)
        if has_dev_fields:
            header_byte |= 0x20
        self.crc_stream.write(bytes([header_byte]))

        # Reserved byte
        self.crc_stream.write(b'\x00')

        # Architecture (little-endian = 0)
        self.crc_stream.write(b'\x00')

        # Global message number (little-endian)
        self.crc_stream.write(struct.pack('<H', message_def.global_num))

        # Number of fields
        self.crc_stream.write(bytes([len(message_def.fields)]))

        # Field definitions
        for field_def in message_def.fields:
            self.crc_stream.write(bytes([field_def.num, field_def.size, field_def.base_type]))

        # Developer field definitions section is present ONLY when the
        # developer data mask bit is set in the header.
        if has_dev_fields:
            # Number of developer fields
            self.crc_stream.write(bytes([len(message_def.developer_fields)]))

            # Developer field definitions (FIT protocol version 2.0+)
            if self.protocol_version >= 32:  # Version 2.0+
                for dev_field_def in message_def.developer_fields:
                    self.crc_stream.write(bytes([
                        dev_field_def.num,
                        dev_field_def.size,
                        dev_field_def.developer_data_index
                    ]))
            else:
                # For older protocol versions, write without developer_data_index
                for dev_field_def in message_def.developer_fields:
                    self.crc_stream.write(bytes([
                        dev_field_def.num,
                        dev_field_def.size,
                        dev_field_def.base_type
                    ]))
