#!/bin/bash

export VERSION=$(git rev-parse --short HEAD)
export BUILD_TIME=$(date -u "+%d-%m-%Y %H:%M:%SZ")
docker compose build
