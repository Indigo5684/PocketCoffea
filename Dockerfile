ARG FROM_IMAGE=gitlab-registry.cern.ch/batch-team/dask-lxplus/lxdask-al9:latest
FROM ${FROM_IMAGE}

ARG CLUSTER=lxplus-el9

ADD . .

# keras (extra "ml") needs a backend; torch comes with the base image
ENV KERAS_BACKEND=torch

RUN echo "=======================================" && \
    echo "Installing PocketCoffea" && \
    echo "on cluster environment: $CLUSTER" && \
    echo "Current time:" $(date) && \
    echo "=======================================" && \
    echo "Installing PocketCoffea" && \
    python -m pip install "setuptools<71" && \
    python -m pip install ".[dask,ml,law,parsl,parton,test]" --verbose
