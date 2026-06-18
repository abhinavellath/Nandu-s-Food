"""Shared boto3 session for ap-south-1."""

import os

import boto3

from src.config.settings import get_settings


def _running_on_lambda() -> bool:
    return bool(os.environ.get("AWS_LAMBDA_FUNCTION_NAME"))


def get_boto_session() -> boto3.Session:
    settings = get_settings()
    # Lambda injects temporary AWS_ACCESS_KEY_ID/SECRET into the environment.
    # Passing those without AWS_SESSION_TOKEN causes UnrecognizedClientException.
    if _running_on_lambda():
        return boto3.Session(region_name=settings.aws_region)
    if settings.aws_access_key_id and settings.aws_secret_access_key:
        return boto3.Session(
            aws_access_key_id=settings.aws_access_key_id,
            aws_secret_access_key=settings.aws_secret_access_key,
            region_name=settings.aws_region,
        )
    if settings.aws_profile:
        return boto3.Session(profile_name=settings.aws_profile, region_name=settings.aws_region)
    return boto3.Session(region_name=settings.aws_region)
