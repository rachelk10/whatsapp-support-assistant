"""Shared pieces of the secretary interface API."""

from dataclasses import dataclass

from fastapi import Query, Request
from pydantic import BaseModel


class Page[T](BaseModel):
    items: list[T]
    total: int
    page: int
    page_size: int


@dataclass(frozen=True)
class Paging:
    page: int
    page_size: int

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.page_size


def paging(page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=100)) -> Paging:
    return Paging(page, page_size)


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None
