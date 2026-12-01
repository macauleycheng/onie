# Makefile fragment for Accton ECS4655-30P Updater
MACHINE_IMAGE_COMPLETE_STAMP = $(STAMPDIR)/machine-image-complete

# SPI NOR loader image with the ONIE U-Boot as BL33.
#
# Built only when ECS4655_LOADER_KIT points to a loader kit exported from the
# Accton loader build (make_onie_loader_kit in the EC_VOB ecs4155 project).
# The kit holds mv_ddr, ATF BL1/BL2/BL31 and the Marvell TIM tool, which are
# not part of ONIE. Example:
#   make MACHINEROOT=../machine/accton MACHINE=accton_ecs4655_30p \
#        ECS4655_LOADER_KIT=/home/build/src/ecs4655-loader-kit all
ECS4655_SPI_LOADER	 = $(IMAGEDIR)/$(MACHINE_PREFIX)-spi-loader.bin
ECS4655_SPI_LOADER_STAMP = $(STAMPDIR)/ecs4655-spi-loader
ECS4655_SPI_LOADER_TOOL	 = $(MACHINEDIR)/scripts/mk-spi-loader.py
MACHINE_IMAGE_PRODUCTS	+= $(ECS4655_SPI_LOADER)

PHONY += machine-image-complete ecs4655-spi-loader
machine-image-complete: $(MACHINE_IMAGE_COMPLETE_STAMP)
$(MACHINE_IMAGE_COMPLETE_STAMP): $(IMAGE_UPDATER_STAMP)
	$(Q) echo ">>> Making update image <<<"
	$(Q) fakeroot -- $(SCRIPTDIR)/onie-mk-installer.sh onie $(ROOTFS_ARCH) $(MACHINEDIR) \
	$(MACHINE_CONF) $(INSTALLER_DIR) \
	$(UPDATER_IMAGE) $(UPDATER_ITB) $(UPDATER_IMAGE_PARTS_PLATFORM)
	$(Q) if [ -z "$(ECS4655_LOADER_KIT)" ] ; then \
		echo "NOTE: ECS4655_LOADER_KIT is not set, no SPI loader image built." ; \
		echo "NOTE: $(UBOOT_INSTALL_IMAGE) is U-Boot (BL33) only." ; \
		echo "NOTE: Do not write it to SPI flash, the board will not boot." ; \
	fi
	$(Q) touch $@

ifneq ($(ECS4655_LOADER_KIT),)
$(MACHINE_IMAGE_COMPLETE_STAMP): $(ECS4655_SPI_LOADER_STAMP)

ecs4655-spi-loader: $(ECS4655_SPI_LOADER_STAMP)
$(ECS4655_SPI_LOADER_STAMP): $(UBOOT_INSTALL_STAMP) $(ECS4655_SPI_LOADER_TOOL) \
			     $(ECS4655_LOADER_KIT)/MANIFEST
	$(Q) rm -f $@ && eval $(PROFILE_STAMP)
	$(Q) echo "==== Building ECS4655 SPI loader image ===="
	$(Q) python3 $(ECS4655_SPI_LOADER_TOOL) --kit $(ECS4655_LOADER_KIT) \
		--bl33 $(UBOOT_INSTALL_IMAGE) --out $(ECS4655_SPI_LOADER) \
		--work $(MBUILDDIR)/spi-loader
	$(Q) touch $@
else
ecs4655-spi-loader:
	$(Q) echo "ERROR: set ECS4655_LOADER_KIT to the loader kit directory" ; false
endif
