from close.edition import BookStore, WallBook
from service import ServiceError


def read_book(store: BookStore, book_id: str) -> WallBook:
    book = store.get(book_id)
    if book is None:
        raise ServiceError(404, 'BOOK_NOT_FOUND', book_id=book_id)
    return book
