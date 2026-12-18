# Y2 microphone and offline voice search

The production config selects `CONFIG_SND_SOC_Y2_MIC`. Recording starts
when an application opens the Y2 Mic Capture PCM and triggers capture.
The PCM uses 48 kHz stereo signed 16-bit samples. There is no boot-time
recording service. The digital check and register display described in
the history below are absent from the production interface.

## Release integration

Build with the matching Y2Reborn checkout next to Y2Linux. The normal
`python3 tools/production/build.py --resume kernel` path rebuilds the kernel
and userspace. For an initial build omit the resume flag. Reusing an old
userspace image cannot add the model.

When Y2Reborn provides `tools/build/stage-voice.sh`, the build downloads
the English Moonshine Tiny model, sherpa-onnx ARM hard-float SDK and matching
header and notices. See [speech.py](../../tools/production/speech.py) for
the pinned URLs and SHA-256 values. A warm `.cache/y2-speech` permits
offline reuse. A bad digest aborts the build. The script uses the Buildroot
compiler and disables developer commands. Only the helper, private shared
libraries, model, tokens, CPU settings and licenses go into
`/usr/lib/y2-speech` (about 71 MiB before compression). ALSA supplies
`/usr/bin/arecord`. Older Reborn sources lacking the script retain typed
search without downloading these inputs.

Verify those files in the assembled system image, then test voice search
with Wi-Fi off, including cancellation and a second search. Confirm that
memory is reclaimed after idle and that typed search remains available
under memory pressure. Use the checks below before release.

## Evidence

The Android image with build display ID Y2-v1.0.0 lists a built-in microphone.
The SHA-256 of its libaudio.primary.default.so is
409430ce670538326110f8f991ead095b0c16df1274fab2e14a8988b69cc4304.
AudioResourceManager::StartInputDevice (0x78f4c) branches on Android input
0x80000004. With persist.af.feature.dmic at its default 0, the branch at
0x791d8 selects preamp mux 8 on devices 16 and 17 and opens device 13.
A runtime override or a different PCB may require another route.

The field sequence comes from AudioMachineDevice::AnalogOpen (0x6017c
case), AnalogSetMux (0x5f68c) and AnalogClose (0x5f8d8). An isolated ARM
emulation intercepted register calls without accessing hardware. The ADC
configuration is the 48 kHz path in SetI2SAdcIn and SetI2SAdcEnable.
Mic 3 routed I03/I04 to O05/O06 (AWB). Register readback matched
but both channels were entirely zero on hardware. Mic 4 uses VUL instead.
In the same stock library Do_input_start at 0x702b0 calls getMemVULSamplerate,
selects O09 and O10, and the ADC path at 0x701dc selects I04 and I03.
SetinputConnection (0x6382c) yields 0x2c bits 0 and 3 for those pairs.
Keep FM on AWB. The VUL and FM DMA engines share IRQ2, so the driver
keeps the existing exclusive capture owner.

[Vendor register definitions](https://android.googlesource.com/kernel/mediatek/+/3be93a68c209393cfe24a842e2d5896a17ea37dc/drivers/misc/mediatek/sound/mt6582/AudDrv_Afe.h)
and [DMA setup](https://android.googlesource.com/kernel/mediatek/+/3be93a68c209393cfe24a842e2d5896a17ea37dc/drivers/misc/mediatek/sound/mt6582/AudDrv_Kernel.c).

## Building and testing

Build kernel, modules and device tree together with the board overlays.
Keep a known-good rollback image.

On a diagnostic player shell, with the tuner and playback stopped and
headphones unplugged, check /proc/asound/pcm for Y2 Mic Capture. Run

    sh tools/audio/y2-mic-check --record

The script runs only on explicit request. It uses the named PCM, records
four seconds to private tmpfs, checks duration, prints per-channel levels
and removes the temporary file. Stay quiet for one second, then speak for
three. Repeat in silence. The first 250 ms are excluded for startup.
A threefold increase above 50 RMS counts without clipping is a screening
threshold. Noise can pass, so confirm intelligibility before selecting a
channel and converting to mono 16 kHz. There is no automatic playback.

Check that a concurrent FM open returns busy, FM still works after capture,
and speaker and headphone playback recover. Test an interrupted recording,
repeated opens and suspend. Inspect kernel logs for mic restore errors.
On a restore error stop testing and power down. Do not promote the option
until release, error and suspend paths have been checked on real hardware,
including idle current after capture. If both channels are silent, verify
the Android runtime mic mode, audio clock and pin routing on that revision
before changing bias or gain.

## Host checks

Run the audio tests with Y2_ARTIFACT_TEST_ROOT pointing to a built DT and
its initramfs, and Y2_PRODUCTION_TEST=1 for a production DT. The microphone
tests exercise register rollback including timed-out writes, disabled-build
permissions, device selection, channel detection, clipping and sample removal.
These tests cannot prove the microphone is electrically connected.

## Mic 5 PMIC uplink

Mic 4 on the test unit returned 181 RMS per channel with Digital Check but
literal zero on both mic inputs. The previous readback did not check the
PMIC digital side. Stock AudioAnalogControl::AnalogOpen calls the platform
helper at 0x5d328 before the machine helper at 0x5d334. Emulating
AudioPlatformDevice::AnalogOpen(13) at 0x5e6c0 with 48000 at offset 308
yields register/value/mask (hex) 10c/100/100, 4028/3c2f/ffff, 4002/10/10,
4016/100/100 when status is clear, and 4000/2/2. TopCtlChangeTrigger
(0x5e5a0) sends the inverse of bit 0 to bit 8. The test uses 0x108 bit 8
instead of the clear alias so it can restore the original clock gate.
The saved interface and rate are restored before reapplying the original
request. With this sequence the owner heard intelligible speech on both
channels. See the [hardware results and remaining checks](../planning/roadmap-gap-audit.md#voice-search-packaging-review--2026-12-17).

[Analog wrapper](https://android.googlesource.com/kernel/mediatek/+/3be93a68c209393cfe24a842e2d5896a17ea37dc/drivers/misc/mediatek/sound/mt6582/AudDrv_Ana.c)
and [PMIC fields](https://android.googlesource.com/kernel/mediatek/+/3be93a68c209393cfe24a842e2d5896a17ea37dc/arch/arm/mach-mt6582/include/mach/upmu_hw.h).
