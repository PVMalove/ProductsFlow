from kernel_domain.enumeration import Enumeration


class ImageContentType(Enumeration):
    JPEG = (1, "image/jpeg", ".jpg")
    PNG = (2, "image/png", ".png")
    WEBP = (3, "image/webp", ".webp")

    def __init__(self, _id: int, _wire_name: str, extension: str) -> None:
        self._extension = extension

    @property
    def extension(self) -> str:
        return self._extension
