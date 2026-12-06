.. _pwrforge_esp32:

ESP32 support in pwrforge
=======================

Creating a project
------------------
::

    pwrforge new --target esp32 --chip <esp32...> [project_name]

Generate a filesystem
---------------------
All files which should be included in the filesystem must be located in the main/fs dir before the command is run.
::

    pwrforge gen --fs

It will generate spiffs.bin file in the build dir

Generate a certs
----------------
Generate certs needed by azure base on dev id
::

    pwrforge gen --certs <dev id as string>

It will generate certs in build/certs/fs dir. This cert should be used in two-way authentication with azure IoTHub.

Generate a single binary image
------------------------------
Generate the single binary image from all binary partitions.
::

    pwrforge gen --bin

It will generate build/flash_image.bin file. This file can be used with a Quick Emulator (qemu).

Building a project
------------------
The project can be built using both pwrforge build of idf.py build commands.

Configure ESP32 project
------------------------
To configure your project for chosen esp32 chipset use --chip when initializing the project.
It's also possible to change it in pwrforge.toml file in **[esp32]** section and run pwrforge update.
The selected chip is applied automatically on the next ESP-IDF build or ``idf.py menuconfig``;
there is no need to run ``idf.py set-target`` manually. When the chip changes, the previous
``sdkconfig`` is saved as ``sdkconfig.old`` and obsolete ESP-IDF CMake caches are reset across build profiles.
Unrelated menuconfig settings are preserved when the chip is unchanged. Store reusable configuration
in ``sdkconfig.defaults`` to retain it across chip changes.

The **[esp32].partitions** list generates ``partitions.csv``. Both ``sdkconfig.defaults`` and an existing
``sdkconfig`` select this custom table automatically, so menuconfig defaults to the memory map in the TOML file.
Flash size defaults to 4 MB to fit the supplied partition map. Explicit flash size settings in
``sdkconfig.defaults`` or ``sdkconfig`` are preserved.
Project creation and updates do not require ESP-IDF to be installed; ESP-IDF completes configuration
when the project is next built or menuconfig is opened.

Presently following chips are supported 'esp32', 'esp32c2', 'esp32c3', 'esp32s2', 'esp32s3'.
