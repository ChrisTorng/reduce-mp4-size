# reduce-mp4-size

![Project preview](docs/project-preview.webp)

Actual CPU-only encoding result using a silent test-pattern video.

Reduce an MP4 to a target file size with FFmpeg. Lower video bitrate first; reduce resolution only below the chosen bitrate ratio. GPU encoders (NVENC, QSV, AMF) are preferred when available; otherwise use CPU. Audio is copied by default.

## Usage

Requires Python 3.6+ and FFmpeg on PATH.

```sh
python reduce_mp4.py 10m input.mp4
python reduce_mp4.py 20m input.mp4 1:30 5:45
python reduce_mp4.py 10m input.mp4 --compress-audio
python reduce_mp4.py 10m input.mp4 --min-bitrate-ratio 0.4
```

Size accepts bytes, `m` or `g`; optional start/end positions accept seconds or minutes:seconds. Audio compression uses AAC up to 128 kbps. Default bitrate ratio: 0.5. The tool retries encoding to target 95–100% of the requested size, then opens the result and offers cleanup of intermediates.

## License

[MIT License](LICENSE).
