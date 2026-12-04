# Android Anland source preparation

The public upstream source is SuperTurtleDev/anland at c1f3916fc10f1c13b862e0672b7d2ed5c7d7b80d. Apply the patches in numeric order. The first patch is the local yudi SELinux addition in the Anland Magisk integration. The third pin selects the released NDK r29 for repeatable GitHub builds. The second patch changes Android consumer acquire-fence handling for the shared renderer path.

See the [upstream source](https://github.com/SuperTurtleDev/anland/tree/c1f3916fc10f1c13b862e0672b7d2ed5c7d7b80d) and the accompanying GPLv3 license.

The GitHub workflow builds the plain arm64 Android app from patched source. Android SDK 36, stable NDK 29.0.14206865, CMake 3.22.1 and Java 17 are the build inputs. The APK from CI is unsigned. Installation and updates use the owner's signing key and matching app configuration. The APK running in the baseline used a separate signing build and its hash is retained in the source manifest.
