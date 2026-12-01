#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0
#
# Build the Accton ECS4655-30P SPI NOR loader image with the ONIE U-Boot.
#
# The AC5X boot ROM reads this layout from SPI NOR offset 0:
#
#   0x000000  TIM (Marvell trusted image module header, non-trusted)
#   0x002000  ddr_init.bin  (mv_ddr)
#   0x030000  bl1.bin       (ATF BL1)
#   0x040000  fip.bin       (ATF FIP: BL2, BL31, BL33 = U-Boot)
#
# Only BL33 comes from the ONIE build. ddr_init, BL1, BL2, BL31 and the TIM
# tool come from a "loader kit" exported from the Accton EC_VOB loader build
# (make_onie_loader_kit). The kit is not part of ONIE because mv_ddr and the
# TIM tool are under Marvell licenses.
#
# Before building the new image, the script rebuilds the Accton reference
# image from the kit (same binaries, Accton BL33) and requires it to be
# byte-identical to the reference image in the kit. This checks the FIP and
# TIM steps.
#
# Python 3.5 compatible (ONIE build container is Debian 9).

import argparse
import hashlib
import os
import shutil
import struct
import subprocess
import sys
import uuid

# Layout used by the Accton loader build (A55_Bootloader_Build.sh)
TIM_OFFSET = 0x0
DDR_OFFSET = 0x2000
BL1_OFFSET = 0x30000
FIP_OFFSET = 0x40000
# The Accton loader partition is 2MB (hwinfo starts at 0x300000)
LOADER_MAX_SIZE = 0x200000

# ATF FIP format (include/tools_share/firmware_image_package.h)
FIP_TOC_HEADER_NAME = 0xAA640001
FIP_TOC_SERIAL = 0x12345678
FIP_UUID_TB_FW = uuid.UUID("5ff9ec0b-4d22-3e4d-a544-c39d81c73f0a")   # BL2
FIP_UUID_SOC_FW = uuid.UUID("47d4086d-4cfe-9846-9b95-2950cbbd5a00")  # BL31
FIP_UUID_NT_FW = uuid.UUID("d6d0eea7-fcea-d54b-9782-9934f234b6e4")   # BL33

KIT_FILES = (
    "bin/ddr_init.bin",
    "bin/bl1.bin",
    "bin/bl2.bin",
    "bin/bl31.bin",
    "tim/TIM0.txt.in",
    "tim/psts_release_13/build_timv4.py",
    "reference/loader-spi.bin",
    "reference/u-boot.bin",
)


def fail(msg):
    sys.stderr.write("mk-spi-loader: ERROR: %s\n" % msg)
    sys.exit(1)


def info(msg):
    sys.stdout.write("mk-spi-loader: %s\n" % msg)
    sys.stdout.flush()


def read(path):
    with open(path, "rb") as f:
        return f.read()


def write(path, data):
    with open(path, "wb") as f:
        f.write(data)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def check_kit(kit):
    for rel in KIT_FILES:
        if not os.path.isfile(os.path.join(kit, rel)):
            fail("loader kit %s: missing %s" % (kit, rel))

    manifest = os.path.join(kit, "MANIFEST")
    if not os.path.isfile(manifest):
        fail("loader kit %s: missing MANIFEST" % kit)
    checked = 0
    with open(manifest) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            digest, rel = line.split(None, 1)
            path = os.path.join(kit, rel)
            if not os.path.isfile(path):
                fail("loader kit: %s listed in MANIFEST is missing" % rel)
            if sha256(read(path)) != digest:
                fail("loader kit: %s does not match MANIFEST" % rel)
            checked += 1
    if checked == 0:
        fail("loader kit: MANIFEST lists no files")
    info("loader kit %s: %d files match MANIFEST" % (kit, checked))


def make_fip(bl2, bl31, bl33):
    entries = ((FIP_UUID_TB_FW, bl2), (FIP_UUID_SOC_FW, bl31),
               (FIP_UUID_NT_FW, bl33))
    header = struct.pack("<IIQ", FIP_TOC_HEADER_NAME, FIP_TOC_SERIAL, 0)
    # One TOC entry per image plus the terminating entry
    toc_size = len(header) + 40 * (len(entries) + 1)
    toc = header
    offset = toc_size
    for uid, blob in entries:
        toc += uid.bytes + struct.pack("<QQQ", offset, len(blob), 0)
        offset += len(blob)
    # Terminating entry: null UUID, offset = end of the package
    toc += b"\0" * 16 + struct.pack("<QQQ", offset, 0, 0)
    return toc + b"".join(blob for uid, blob in entries)


def make_tim(kit, work, ddr, bl1, fip):
    """Run the kit TIM tool on ddr_init.bin, bl1.bin and fip.bin in work."""
    if os.path.isdir(work):
        shutil.rmtree(work)
    os.makedirs(work)
    write(os.path.join(work, "ddr_init.bin"), ddr)
    write(os.path.join(work, "bl1.bin"), bl1)
    write(os.path.join(work, "fip.bin"), fip)

    with open(os.path.join(kit, "tim", "TIM0.txt.in")) as f:
        tim_text = f.read().replace("@WORK@", os.path.abspath(work))
    tim_txt = os.path.join(work, "TIM0.txt")
    with open(tim_txt, "w") as f:
        f.write(tim_text)

    tool = os.path.join(kit, "tim", "psts_release_13", "build_timv4.py")
    out_name = "TIMV4_Binary.bin"
    cmd = [sys.executable, tool, "-timv4", "-in_timtext", tim_txt,
           "-working", os.path.abspath(work) + "/", "-output_file", out_name]
    log_path = os.path.join(work, "tim.log")
    with open(log_path, "w") as log:
        ret = subprocess.call(cmd, cwd=work, stdout=log,
                              stderr=subprocess.STDOUT)
    tim_bin = os.path.join(work, out_name)
    if ret != 0 or not os.path.isfile(tim_bin):
        with open(log_path) as log:
            sys.stderr.write(log.read())
        fail("TIM tool failed (exit %d), log: %s" % (ret, log_path))
    return read(tim_bin)


def pad_to(data, offset):
    if len(data) > offset:
        fail("image part overlaps offset 0x%x (size 0x%x)"
             % (offset, len(data)))
    return data + b"\0" * (offset - len(data))


def assemble(tim, ddr, bl1, fip):
    image = pad_to(tim, DDR_OFFSET) + ddr
    image = pad_to(image, BL1_OFFSET) + bl1
    image = pad_to(image, FIP_OFFSET) + fip
    # Same tail padding as A55_Bootloader_Build.sh (4 bytes when already
    # aligned)
    image += b"\0" * (4 - (len(fip) % 4))
    return image


def build(kit, work, bl33):
    ddr = read(os.path.join(kit, "bin", "ddr_init.bin"))
    bl1 = read(os.path.join(kit, "bin", "bl1.bin"))
    bl2 = read(os.path.join(kit, "bin", "bl2.bin"))
    bl31 = read(os.path.join(kit, "bin", "bl31.bin"))
    fip = make_fip(bl2, bl31, bl33)
    tim = make_tim(kit, work, ddr, bl1, fip)
    return assemble(tim, ddr, bl1, fip)


def main():
    parser = argparse.ArgumentParser(
        description="Build the ECS4655-30P SPI loader image")
    parser.add_argument("--kit", required=True, help="loader kit directory")
    parser.add_argument("--bl33", required=True,
                        help="U-Boot image (u-boot-dtb.bin) to use as BL33")
    parser.add_argument("--out", required=True, help="output SPI image")
    parser.add_argument("--work", required=True, help="work directory")
    args = parser.parse_args()

    kit = os.path.abspath(args.kit)
    if not os.path.isdir(kit):
        fail("loader kit directory not found: %s" % kit)
    if not os.path.isfile(args.bl33):
        fail("BL33 image not found: %s" % args.bl33)
    check_kit(kit)

    # Self test: the kit must rebuild the Accton reference image exactly
    ref_image = read(os.path.join(kit, "reference", "loader-spi.bin"))
    ref_bl33 = read(os.path.join(kit, "reference", "u-boot.bin"))
    test = build(kit, os.path.join(args.work, "selftest"), ref_bl33)
    if test != ref_image:
        write(os.path.join(args.work, "selftest.bin"), test)
        fail("self test failed: rebuilt Accton reference image differs "
             "(see %s/selftest.bin)" % args.work)
    info("self test passed: Accton reference image rebuilt byte-identical")

    image = build(kit, os.path.join(args.work, "image"), read(args.bl33))
    if len(image) > LOADER_MAX_SIZE:
        fail("image is 0x%x bytes, larger than the 0x%x loader partition"
             % (len(image), LOADER_MAX_SIZE))
    tmp = args.out + ".tmp"
    write(tmp, image)
    os.rename(tmp, args.out)
    info("wrote %s (%d bytes, sha256 %s)"
         % (args.out, len(image), sha256(image)))


if __name__ == "__main__":
    main()
