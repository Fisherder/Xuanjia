CC ?= i686-w64-mingw32-gcc
TARGET := aisecedu-agent.exe
SRC := aisecedu_agent.c
CFLAGS := -std=c99 -Os -Wall -Wextra -ffunction-sections -fdata-sections -D_WIN32_WINNT=0x0500
LDFLAGS := -s -Wl,--gc-sections -luser32 -lgdi32 -lkernel32 -lshell32
MAX_BYTES := 204800

.PHONY: all clean check-size

all: $(TARGET) check-size

$(TARGET): $(SRC)
	$(CC) $(CFLAGS) -o $@ $< $(LDFLAGS)

check-size: $(TARGET)
	@size=$$(wc -c < $(TARGET)); \
	echo "$(TARGET) size: $$size bytes (limit: $(MAX_BYTES))"; \
	test "$$size" -le "$(MAX_BYTES)"

clean:
	rm -f $(TARGET)
