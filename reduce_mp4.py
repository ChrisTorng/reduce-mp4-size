#!/usr/bin/env python
import argparse
import os
import re
import subprocess
import sys
import time
import json

DEFAULT_AUDIO_BITRATE = 128_000
MIN_VIDEO_BITRATE_RATIO = 0.5

def parse_size(size_str):
    """Parse size string like '10m', '1g' to bytes."""
    size_str = size_str.lower()
    if size_str.endswith('k'):
        return int(float(size_str[:-1]) * 1024)
    elif size_str.endswith('m'):
        return int(float(size_str[:-1]) * 1024 * 1024)
    elif size_str.endswith('g'):
        return int(float(size_str[:-1]) * 1024 * 1024 * 1024)
    else:
        try:
            return int(size_str)
        except ValueError:
            raise ValueError(f"Invalid size format: {size_str}")


def parse_time(time_str):
    """Parse time string like 'm:s.f' or seconds."""
    if ':' in time_str:
        parts = time_str.split(':')
        if len(parts) == 2:
            minutes, seconds = parts
            return float(minutes) * 60 + float(seconds)
        else:
            raise ValueError(f"Invalid time format: {time_str}")
    else:
        return float(time_str)


def format_size(size_bytes):
    """Format bytes to human-readable size."""
    if size_bytes < 1024:
        return f"{size_bytes} bytes"
    elif size_bytes < 1024 * 1024:
        return f"{size_bytes/1024:.2f} KB"
    elif size_bytes < 1024 * 1024 * 1024:
        return f"{size_bytes/(1024*1024):.2f} MB"
    else:
        return f"{size_bytes/(1024*1024*1024):.2f} GB"


def get_video_info(filename):
    """獲取影片資訊使用 ffprobe。"""
    # 調用 ffprobe 獲取影片資訊
    cmd = [
        "ffprobe",
        "-v", "error",
        "-show_entries", "stream=index,codec_type,width,height,bit_rate,duration",
        "-show_entries", "format=duration,size,bit_rate",
        "-of", "json",  # 使用 JSON 輸出格式更可靠
        filename
    ]
    
    try:
        output = subprocess.check_output(cmd, stderr=subprocess.STDOUT, universal_newlines=True)
        data = json.loads(output)
        
        # 從 JSON 中提取資訊
        streams = data.get('streams', [])
        format_info = data.get('format', {})

        video_stream = next((s for s in streams if s.get('codec_type') == 'video'), {})
        audio_stream = next((s for s in streams if s.get('codec_type') == 'audio'), {})

        has_audio = bool(audio_stream)
        
        # 獲取寬度和高度
        width = int(video_stream.get('width', 0) or 0)
        height = int(video_stream.get('height', 0) or 0)
        if width <= 0 or height <= 0:
            raise ValueError("無法取得影片解析度")
        
        # 獲取位元速率，優先從串流中獲取，如果沒有則從格式資訊計算
        video_bit_rate = None
        if video_stream.get('bit_rate') not in (None, 'N/A'):
            video_bit_rate = int(video_stream['bit_rate'])

        audio_bit_rate = None
        if audio_stream.get('bit_rate') not in (None, 'N/A'):
            audio_bit_rate = int(audio_stream['bit_rate'])
        
        # 獲取持續時間
        duration = None
        if video_stream.get('duration') not in (None, 'N/A'):
            duration = float(video_stream['duration'])
        elif format_info.get('duration') not in (None, 'N/A'):
            duration = float(format_info['duration'])
        
        # 獲取檔案大小
        file_size = int(format_info.get('size', 0) or 0)

        # 獲取格式層級的位元速率
        format_bit_rate = None
        if format_info.get('bit_rate') not in (None, 'N/A'):
            format_bit_rate = int(format_info['bit_rate'])
        
        # 如果位元速率沒有從 ffprobe 獲取，則進行計算
        total_bit_rate = format_bit_rate
        if total_bit_rate is None and duration and file_size:
            total_bit_rate = int((file_size * 8) / duration)

        if video_bit_rate is None and total_bit_rate is not None:
            if audio_bit_rate is not None:
                video_bit_rate = max(total_bit_rate - audio_bit_rate, 0)
            else:
                video_bit_rate = total_bit_rate

        if audio_bit_rate is None and total_bit_rate is not None and video_bit_rate is not None:
            audio_bit_rate = max(total_bit_rate - video_bit_rate, 0)

        if not has_audio:
            audio_bit_rate = 0

        if duration is None or duration <= 0:
            raise ValueError("無法取得影片時長")
        if video_bit_rate is None or video_bit_rate <= 0:
            raise ValueError("無法取得影片位元速率")
        
        return {
            'duration': duration,
            'size': file_size,
            'width': width,
            'height': height,
            'bit_rate': video_bit_rate,
            'audio_bit_rate': audio_bit_rate,
            'has_audio': has_audio
        }
    except (subprocess.CalledProcessError, json.JSONDecodeError, ValueError, IndexError, KeyError) as e:
        print(f"分析影片時發生錯誤: {e}")
        sys.exit(1)


def get_audio_settings(video_info, compress_audio):
    """決定音訊位元率與 ffmpeg 參數。"""
    if not video_info.get('has_audio'):
        return 0, ["-an"], "none"

    if compress_audio:
        target_audio_bitrate = DEFAULT_AUDIO_BITRATE
        if video_info.get('audio_bit_rate'):
            target_audio_bitrate = min(video_info['audio_bit_rate'], DEFAULT_AUDIO_BITRATE)
        return target_audio_bitrate, ["-c:a", "aac", "-b:a", f"{target_audio_bitrate}"], "compress"

    audio_bit_rate = video_info.get('audio_bit_rate')
    return audio_bit_rate or 0, ["-c:a", "copy"], "copy"


def calculate_new_parameters(video_info, target_size, start_time=None, end_time=None, audio_bitrate=0, min_bitrate_ratio=MIN_VIDEO_BITRATE_RATIO):
    """Calculate new resolution and bitrate based on target size."""
    # Calculate actual video duration
    if start_time is None:
        start_time = 0
    if end_time is None:
        end_time = video_info['duration']
    
    output_duration = end_time - start_time
    
    # Calculate target bitrate (bits per second)
    # Target size is 97.5% to account for container overhead
    target_total_bitrate = int((target_size * 8 * 0.975) / output_duration)
    target_video_bitrate = int(target_total_bitrate - (audio_bitrate or 0))
    if target_video_bitrate <= 0:
        raise ValueError("目標大小過小，無法容納音訊")
    
    # Original aspect ratio
    aspect_ratio = video_info['width'] / video_info['height']
    
    # Only reduce resolution if target bitrate is too low
    min_video_bitrate = int(video_info['bit_rate'] * min_bitrate_ratio)
    if min_video_bitrate > 0 and target_video_bitrate < min_video_bitrate:
        scale_factor = (target_video_bitrate / min_video_bitrate) ** 0.5
    else:
        scale_factor = 1.0

    # Resolution scaling factor (square root of bitrate ratio)
    scale_factor = max(min(scale_factor, 1.0), 0.2)  # Limit scaling
    
    # Calculate new dimensions (must be even)
    new_width = 2 * round((video_info['width'] * scale_factor) / 2)
    new_height = 2 * round((new_width / aspect_ratio) / 2)
    
    # Ensure minimum resolution
    new_width = max(new_width, 320)
    new_height = max(new_height, 240)
    
    # Adjust bitrate if resolution couldn't be reduced enough
    adjusted_bitrate = target_video_bitrate
    
    return {
        'width': int(new_width),
        'height': int(new_height),
        'bit_rate': adjusted_bitrate,
        'total_bit_rate': target_total_bitrate
    }


def process_video(input_file, target_size, start_time=None, end_time=None, compress_audio=False, min_bitrate_ratio=MIN_VIDEO_BITRATE_RATIO, iteration=1, max_iterations=5):
    """Process video to match target size."""
    if not os.path.exists(input_file):
        print(f"Error: File '{input_file}' not found.")
        return None
    
    video_info = get_video_info(input_file)
    audio_bitrate, audio_args, audio_mode = get_audio_settings(video_info, compress_audio)
    
    # Calculate output duration
    if start_time is None:
        start_time = 0
    if end_time is None:
        end_time = video_info['duration']
    
    output_duration = end_time - start_time
    
    # Display original video information
    print(f"\nOriginal Video Information:")
    print(f"Resolution: {video_info['width']}x{video_info['height']}")
    print(f"Video Bit Rate: {video_info['bit_rate']/1000:.2f} Kbps")
    if video_info.get('has_audio'):
        if video_info.get('audio_bit_rate'):
            print(f"Audio Bit Rate: {video_info['audio_bit_rate']/1000:.2f} Kbps")
        else:
            print("Audio Bit Rate: unknown")
    print(f"Duration: {video_info['duration']:.2f} seconds")
    print(f"File Size: {format_size(video_info['size'])}")
    print(f"Size per second: {format_size(video_info['size']/video_info['duration'])}/s")
    print(f"Size per minute: {format_size(video_info['size']/video_info['duration']*60)}/min")
    
    # Calculate new parameters
    try:
        new_params = calculate_new_parameters(
            video_info,
            target_size,
            start_time,
            end_time,
            audio_bitrate=audio_bitrate,
            min_bitrate_ratio=min_bitrate_ratio
        )
    except ValueError as e:
        print(e)
        return None
    
    # Display target information
    print(f"\nTarget Information:")
    print(f"Target Size: {format_size(target_size)}")
    print(f"Target Duration: {output_duration:.2f} seconds")
    print(f"Calculated Resolution: {new_params['width']}x{new_params['height']}")
    print(f"Target Video Bit Rate: {new_params['bit_rate']/1000:.2f} Kbps")
    if audio_mode == "copy":
        if video_info.get('has_audio'):
            if audio_bitrate:
                print(f"Audio: copy ({audio_bitrate/1000:.2f} Kbps)")
            else:
                print("Audio: copy (bitrate unknown)")
    elif audio_mode == "compress":
        print(f"Audio: aac {audio_bitrate/1000:.2f} Kbps")
    print(f"Target Total Bit Rate: {new_params['total_bit_rate']/1000:.2f} Kbps")
    print(f"Estimated Size per second: {format_size(new_params['total_bit_rate']/8)}/s")
    print(f"Estimated Size per minute: {format_size(new_params['total_bit_rate']/8*60)}/min")
    
    # Create output filename
    base_name, ext = os.path.splitext(input_file)
    output_file = f"{base_name}_{new_params['width']}x{new_params['height']}_{int(new_params['bit_rate']/1000)}kbps{ext}"
    
    # Prepare ffmpeg command
    cmd = ["ffmpeg", "-y"]
    
    # Add time parameters if specified
    if start_time > 0:
        cmd.extend(["-ss", str(start_time)])
    
    cmd.extend(["-i", input_file])
    
    if end_time < video_info['duration']:
        cmd.extend(["-t", str(output_duration)])
    
    cmd.extend([
        "-c:v", "libx264",
        "-b:v", f"{new_params['bit_rate']}",
        "-maxrate", f"{int(new_params['bit_rate'] * 1.5)}",
        "-bufsize", f"{int(new_params['bit_rate'] * 3)}",
        "-vf", f"scale={new_params['width']}:{new_params['height']}"
    ])

    cmd.extend(audio_args)

    cmd.extend([
        "-movflags", "+faststart",
        output_file
    ])
    
    print(f"\nProcessing video... (Iteration {iteration})")
    # print(f"Command: {' '.join(cmd)}")
    
    try:
        subprocess.run(cmd, check=True)
        
        # Check resulting file size
        if os.path.exists(output_file):
            output_size = os.path.getsize(output_file)
            output_percentage = (output_size / target_size) * 100
            
            print(f"Output file: {output_file}")
            print(f"Output size: {format_size(output_size)} ({output_percentage:.2f}% of target)")
            
            # Check if we need to try again
            if output_percentage > 100:  # Too large
                if iteration < max_iterations:
                    print(f"File is too large. Trying again with more aggressive settings...")
                    # Adjust target size down to compensate
                    adjusted_target = int(target_size * (target_size / output_size) * 0.95)
                    return process_video(input_file, adjusted_target, start_time, end_time, compress_audio, min_bitrate_ratio, iteration + 1, max_iterations)
                else:
                    print("Max iterations reached. Using best result.")
            elif output_percentage < 95:  # Too small
                if iteration < max_iterations:
                    print(f"File is too small. Trying again with less aggressive settings...")
                    # Adjust target size up to get closer to target
                    adjusted_target = int(target_size * (target_size / output_size) * 1.05)
                    return process_video(input_file, adjusted_target, start_time, end_time, compress_audio, min_bitrate_ratio, iteration + 1, max_iterations)
                else:
                    print("Max iterations reached. Using best result.")
            
            return output_file
    except subprocess.CalledProcessError as e:
        print(f"Error processing video: {e}")
        return None


def play_video(filename):
    """Play video with system default player."""
    print(f"\nPlaying: {filename}")
    
    if sys.platform == "win32":
        os.startfile(filename)
    elif sys.platform == "darwin":
        subprocess.call(["open", filename])
    else:
        subprocess.call(["xdg-open", filename])


def cleanup_files(successful_file):
    """Clean up intermediate files."""
    base_dir = os.path.dirname(successful_file)
    base_name, ext = os.path.splitext(os.path.basename(successful_file))
    
    # Extract original filename pattern
    original_pattern = re.match(r'^(.+?)_\d+x\d+_\d+kbps', base_name)
    if not original_pattern:
        return
    
    original_name = original_pattern.group(1)
    
    # Find all similar files
    for file in os.listdir(base_dir):
        if file.endswith(ext) and file.startswith(original_name) and file != os.path.basename(successful_file):
            if re.search(r'_\d+x\d+_\d+kbps', file):
                file_path = os.path.join(base_dir, file)
                print(f"Removing: {file}")
                os.remove(file_path)


def main():
    parser = argparse.ArgumentParser(description="Reduce MP4 file size to target size.")
    parser.add_argument("target_size", help="Target file size (e.g. 10m, 1g)")
    parser.add_argument("input_file", help="Input MP4 file")
    parser.add_argument("start_time", nargs="?", help="Start time (m:s.f or seconds)", default=None)
    parser.add_argument("end_time", nargs="?", help="End time (m:s.f or seconds)", default=None)
    parser.add_argument("--compress-audio", action="store_true", help="Re-encode audio at a lower bitrate")
    parser.add_argument("--min-bitrate-ratio", type=float, default=MIN_VIDEO_BITRATE_RATIO, help="Only reduce resolution when target video bitrate is below original bitrate * ratio (0-1)")
    
    args = parser.parse_args()
    
    # Parse target size
    try:
        target_size = parse_size(args.target_size)
    except ValueError as e:
        print(e)
        return
    
    # Parse time arguments
    start_time = None
    end_time = None
    
    if args.start_time:
        try:
            start_time = parse_time(args.start_time)
        except ValueError as e:
            print(e)
            return
    
    if args.end_time:
        try:
            end_time = parse_time(args.end_time)
        except ValueError as e:
            print(e)
            return

    if args.min_bitrate_ratio <= 0 or args.min_bitrate_ratio > 1:
        print("min-bitrate-ratio must be between 0 and 1")
        return
    
    # Process video
    output_file = process_video(
        args.input_file,
        target_size,
        start_time,
        end_time,
        compress_audio=args.compress_audio,
        min_bitrate_ratio=args.min_bitrate_ratio
    )
    
    if output_file and os.path.exists(output_file):
        # Play the output file
        play_video(output_file)
        
        # Wait for video to play and ask about cleanup
        input("\nPress Enter when you're done watching the video...")
        
        choice = input("Do you want to clean up intermediate files? (y/n): ")
        if choice.lower() == 'y':
            cleanup_files(output_file)
            print("Cleanup completed.")


if __name__ == "__main__":
    main()
