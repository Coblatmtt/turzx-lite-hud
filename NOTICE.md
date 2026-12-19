# Protocol, dependencies and assets

## Hardware interoperability

The Windows transport in `usb_screen.py` targets the 8-inch 800 × 1280 USB panel identified by `1CBE:0080`. The command numbers, framing bytes and fixed DES input are device interoperability values shared by this protocol. The constant is public and identical across compatible clients. It carries no user account or device identity. The framing offers no application-level protection for sensitive data.

The following public sources were used to check compatibility details. This repository does not bundle their implementations or any vendor utility.

- [TURZX USB protocol notes](https://github.com/syntensa/libre-panel/blob/main/docs/protocol/turzx-usb.md) document the packet layout, fixed framing value and JPEG transfer. Observations for other panel sizes need separate verification.
- [TurzxOpenSource device table](https://github.com/xushouzun/TurzxOpenSource) lists the Win207 hardware ID and dimensions.
- [HWiNFO shared memory format](https://github.com/TamamoOfficial/dsh-agent-hardware-sensors/blob/main/docs/hwinfo-sensor-format.md) and [a public SM2 layout reference](https://github.com/kallex/PromDapterHWiNFO/blob/master/HWiNFODataProvider/HWiNFOProvider.cs) describe the packed header and reading entries used to validate the parser.
- [libusb for Windows](https://github.com/libusb/libusb/wiki/Windows) documents backend limitations. The optional Windows restart command uses [PnPUtil](https://learn.microsoft.com/en-us/windows-hardware/drivers/devtest/pnputil-command-syntax#restart-device).

## Installed separately

The MIT license in this repository covers the project's own work. Check the actual versions you distribute and preserve the corresponding notices when packaging third-party code.

| Distribution | Import | License information |
|---|---|---|
| [Pillow](https://pypi.org/project/Pillow/) | `PIL` | MIT-CMU / historical PIL terms, depending on version |
| [psutil](https://pypi.org/project/psutil/) | `psutil` | BSD-3-Clause |
| [PyCryptodome](https://pypi.org/project/pycryptodome/) | `Crypto` | See upstream license and per-file notices including BSD, MIT and public domain terms |
| [PyUSB](https://pypi.org/project/pyusb/) | `usb` | BSD |
| [libusb-package](https://pypi.org/project/libusb-package/) | `libusb_package` | Python wrapper Apache-2.0, underlying libusb LGPL-2.1 |

Windows, HWiNFO and NVIDIA components remain separately licensed. No DLL, executable, firmware or font file is included. The published raster previews used the locally installed [HarmonyOS Sans](https://developer.huawei.com/consumer/en/doc/design-guides/font-0000001828772001) family and [Consolas](https://learn.microsoft.com/en-us/typography/fonts/font-faq). The renderer uses fonts already available on the host. Verify any custom font license before sharing rendered assets.

## Preview assets

`make_preview.py` renders the PNG and GIF from synthetic samples in `demo.py`. Example addresses are from [RFC 5737](https://www.rfc-editor.org/rfc/rfc5737.html). Device and product names identify compatibility. All marks belong to their respective owners.
