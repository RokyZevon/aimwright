def decode_chunks(chunks: list[bytes]) -> str:
    return "".join(chunk.decode("utf-8") for chunk in chunks)
