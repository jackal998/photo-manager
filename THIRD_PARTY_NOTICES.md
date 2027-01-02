# Third-party notices

Components redistributed inside the packaged Windows release
(`photo-manager-<version>-windows-x64.zip`). Python dependencies installed
from PyPI at build time are listed in `requirements.txt` and keep their own
licences; this file covers the binaries the release **ships**.

## FFmpeg (ffmpeg.exe, ffprobe.exe and their shared libraries)

- **Upstream:** <https://ffmpeg.org/>
- **Build:** BtbN/FFmpeg-Builds, win64 **LGPL shared** variant
- **Release tag:** `autobuild-2026-09-05-13-10`
  (<https://github.com/BtbN/FFmpeg-Builds/releases/tag/autobuild-2026-09-05-13-10>)
- **Asset:** `ffmpeg-n9.0.1-26-g5c8e7e2433-win64-lgpl-shared-9.0.zip`
- **SHA-256:** `f0f6eba08f6d03ddf86a259133710d129b1b373bdbff7b4ed2c6c78bc8dca634`
  (verified by `.github/workflows/release.yml` before the archive is opened;
  matches the publisher's `checksums.sha256` for the same tag)
- **Version reported by the binaries:** `n9.0.1-26-g5c8e7e2433-20260905`
- **Licence:** GNU Lesser General Public License v3 (the build is configured
  `--enable-version3`). The verbatim text is reproduced below and also ships
  in the bundle as `_internal\ffmpeg\FFMPEG-LICENSE.txt`.

Redistributed, unmodified, exactly as published in that release asset —
nine files, all in `_internal\ffmpeg\`:

| File | Bytes |
|---|---|
| `ffmpeg.exe` | 538,112 |
| `ffprobe.exe` | 227,328 |
| `avcodec-63.dll` | 71,069,184 |
| `avfilter-12.dll` | 30,015,488 |
| `avformat-63.dll` | 22,153,728 |
| `avdevice-63.dll` | 3,923,968 |
| `avutil-61.dll` | 2,939,392 |
| `swscale-10.dll` | 2,479,616 |
| `swresample-7.dll` | 722,944 |

(The archive's `ffplay.exe` and its HTML documentation are not
redistributed.) The two executables are invoked as separate processes by
`infrastructure/transcode_service.py`; nothing in this application links
against FFmpeg's libraries — the DLLs are here because the shared build's
own executables need them, and they are kept in their own directory because
Windows searches an executable's own directory first, so `ffmpeg.exe` loads
the libraries it was built against.

The LGPL variant is used deliberately so that no GPL-only component
(notably `libx264`, `libx265`, `libxvid`, all disabled in this build) is
redistributed. Re-linking rights under LGPL §4 are satisfied by the
upstream source: the exact commit is `5c8e7e2433` on the `release/9.0`
branch of <https://github.com/FFmpeg/FFmpeg>, and the full build recipe is
published at <https://github.com/BtbN/FFmpeg-Builds>. Because this is the
shared build, the libraries can also simply be replaced in place.

Replacing the shipped set is supported and needs no rebuild: the app looks
for `ffmpeg\ffmpeg.exe` next to `photo-manager.exe` before the bundled copy
and before PATH, so a complete replacement set dropped in that directory
wins.

## SigLIP 2 (the model of the search)

Not part of the release: the app fetches it from Hugging Face when the user wants to search by words, and checks each file
against the SHA-256 in `infrastructure/model_files.py`.

- **Model:** SigLIP 2, `google/siglip2-base-patch16-224`, by Google
- **Form:** ONNX, by onnx-community
  (<https://huggingface.co/onnx-community/siglip2-base-patch16-224-ONNX>, version `dedd1e35000301332db9d8d769b3c0f9d5af72ad`)
- **Licence:** Apache License 2.0 (<https://www.apache.org/licenses/LICENSE-2.0>)

## GeoNames (the places of the search)

`_internal\infrastructure\places.npz` says which country, region and district a coordinate lies in, and knows the names of places
in Chinese, Japanese and English.

- **Source:** GeoNames, <https://www.geonames.org>, files of <https://download.geonames.org/export/dump/>, December 2026
- **Changed:** shortened and packed by `scripts/build_places.py`; the names are in it as numbers only
- **Licence:** Creative Commons Attribution 4.0 (<https://creativecommons.org/licenses/by/4.0/>)

---

## GNU Lesser General Public License v3 — as shipped in the FFmpeg build above

                   GNU LESSER GENERAL PUBLIC LICENSE
                       Version 3, 29 June 2007

 Copyright (C) 2007 Free Software Foundation, Inc. <http://fsf.org/>
 Everyone is permitted to copy and distribute verbatim copies
 of this license document, but changing it is not allowed.


  This version of the GNU Lesser General Public License incorporates
the terms and conditions of version 3 of the GNU General Public
License, supplemented by the additional permissions listed below.

  0. Additional Definitions.

  As used herein, "this License" refers to version 3 of the GNU Lesser
General Public License, and the "GNU GPL" refers to version 3 of the GNU
General Public License.

  "The Library" refers to a covered work governed by this License,
other than an Application or a Combined Work as defined below.

  An "Application" is any work that makes use of an interface provided
by the Library, but which is not otherwise based on the Library.
Defining a subclass of a class defined by the Library is deemed a mode
of using an interface provided by the Library.

  A "Combined Work" is a work produced by combining or linking an
Application with the Library.  The particular version of the Library
with which the Combined Work was made is also called the "Linked
Version".

  The "Minimal Corresponding Source" for a Combined Work means the
Corresponding Source for the Combined Work, excluding any source code
for portions of the Combined Work that, considered in isolation, are
based on the Application, and not on the Linked Version.

  The "Corresponding Application Code" for a Combined Work means the
object code and/or source code for the Application, including any data
and utility programs needed for reproducing the Combined Work from the
Application, but excluding the System Libraries of the Combined Work.

  1. Exception to Section 3 of the GNU GPL.

  You may convey a covered work under sections 3 and 4 of this License
without being bound by section 3 of the GNU GPL.

  2. Conveying Modified Versions.

  If you modify a copy of the Library, and, in your modifications, a
facility refers to a function or data to be supplied by an Application
that uses the facility (other than as an argument passed when the
facility is invoked), then you may convey a copy of the modified
version:

   a) under this License, provided that you make a good faith effort to
   ensure that, in the event an Application does not supply the
   function or data, the facility still operates, and performs
   whatever part of its purpose remains meaningful, or

   b) under the GNU GPL, with none of the additional permissions of
   this License applicable to that copy.

  3. Object Code Incorporating Material from Library Header Files.

  The object code form of an Application may incorporate material from
a header file that is part of the Library.  You may convey such object
code under terms of your choice, provided that, if the incorporated
material is not limited to numerical parameters, data structure
layouts and accessors, or small macros, inline functions and templates
(ten or fewer lines in length), you do both of the following:

   a) Give prominent notice with each copy of the object code that the
   Library is used in it and that the Library and its use are
   covered by this License.

   b) Accompany the object code with a copy of the GNU GPL and this license
   document.

  4. Combined Works.

  You may convey a Combined Work under terms of your choice that,
taken together, effectively do not restrict modification of the
portions of the Library contained in the Combined Work and reverse
engineering for debugging such modifications, if you also do each of
the following:

   a) Give prominent notice with each copy of the Combined Work that
   the Library is used in it and that the Library and its use are
   covered by this License.

   b) Accompany the Combined Work with a copy of the GNU GPL and this license
   document.

   c) For a Combined Work that displays copyright notices during
   execution, include the copyright notice for the Library among
   these notices, as well as a reference directing the user to the
   copies of the GNU GPL and this license document.

   d) Do one of the following:

       0) Convey the Minimal Corresponding Source under the terms of this
       License, and the Corresponding Application Code in a form
       suitable for, and under terms that permit, the user to
       recombine or relink the Application with a modified version of
       the Linked Version to produce a modified Combined Work, in the
       manner specified by section 6 of the GNU GPL for conveying
       Corresponding Source.

       1) Use a suitable shared library mechanism for linking with the
       Library.  A suitable mechanism is one that (a) uses at run time
       a copy of the Library already present on the user's computer
       system, and (b) will operate properly with a modified version
       of the Library that is interface-compatible with the Linked
       Version.

   e) Provide Installation Information, but only if you would otherwise
   be required to provide such information under section 6 of the
   GNU GPL, and only to the extent that such information is
   necessary to install and execute a modified version of the
   Combined Work produced by recombining or relinking the
   Application with a modified version of the Linked Version. (If
   you use option 4d0, the Installation Information must accompany
   the Minimal Corresponding Source and Corresponding Application
   Code. If you use option 4d1, you must provide the Installation
   Information in the manner specified by section 6 of the GNU GPL
   for conveying Corresponding Source.)

  5. Combined Libraries.

  You may place library facilities that are a work based on the
Library side by side in a single library together with other library
facilities that are not Applications and are not covered by this
License, and convey such a combined library under terms of your
choice, if you do both of the following:

   a) Accompany the combined library with a copy of the same work based
   on the Library, uncombined with any other library facilities,
   conveyed under the terms of this License.

   b) Give prominent notice with the combined library that part of it
   is a work based on the Library, and explaining where to find the
   accompanying uncombined form of the same work.

  6. Revised Versions of the GNU Lesser General Public License.

  The Free Software Foundation may publish revised and/or new versions
of the GNU Lesser General Public License from time to time. Such new
versions will be similar in spirit to the present version, but may
differ in detail to address new problems or concerns.

  Each version is given a distinguishing version number. If the
Library as you received it specifies that a certain numbered version
of the GNU Lesser General Public License "or any later version"
applies to it, you have the option of following the terms and
conditions either of that published version or of any later version
published by the Free Software Foundation. If the Library as you
received it does not specify a version number of the GNU Lesser
General Public License, you may choose any version of the GNU Lesser
General Public License ever published by the Free Software Foundation.

  If the Library as you received it specifies that a proxy can decide
whether future versions of the GNU Lesser General Public License shall
apply, that proxy's public statement of acceptance of any version is
permanent authorization for you to choose that version for the
Library.
