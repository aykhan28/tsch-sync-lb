CONTIKI_PROJECT = tsch-root tsch-node
all: $(CONTIKI_PROJECT)

PLATFORMS_ONLY = cooja

PROJECT_SOURCEFILES += sync-lb-common.c

MAKE_MAC = MAKE_MAC_TSCH
MAKE_ROUTING = MAKE_ROUTING_RPL_LITE

CONTIKI = ../third_party/contiki-ng
include $(CONTIKI)/Makefile.include
