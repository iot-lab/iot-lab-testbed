# Docker images of the IoT-LAB services (README.md): one directory per
# image, fitiotlab/iot-lab-<directory>
#
#   make <image> [TAG=<tag>]    build one image, e.g. make dhcp
#   make all [TAG=<tag>]        build every image
#   make push-<image> TAG=<tag> push one image (docker login first)

IMAGE_PREFIX ?= fitiotlab/iot-lab-
TAG ?= latest

IMAGES = $(patsubst %/Dockerfile,%,$(sort $(wildcard */Dockerfile)))

.PHONY: all list $(IMAGES) $(addprefix push-,$(IMAGES))

all: $(IMAGES)

list:
	@echo $(IMAGES)

$(IMAGES):
	docker build -t $(IMAGE_PREFIX)$@:$(TAG) $@

$(addprefix push-,$(IMAGES)): push-%: %
	docker push $(IMAGE_PREFIX)$*:$(TAG)
