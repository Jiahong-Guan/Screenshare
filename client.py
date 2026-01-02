import json
import socket
import struct
import time
from typing import Optional, Dict, List, Any, Tuple

import cv2
import mss
import sys
import logging
import numpy as np
import pyautogui
import screeninfo
from colorama import init, Fore, Back, Style
from PIL import Image, ImageGrab


init(autoreset=True)


class ColorFormatter(logging.Formatter):
    COLORS = {
        logging.DEBUG: Fore.YELLOW,
        logging.INFO: Fore.CYAN,
        logging.WARNING: Fore.YELLOW,
        logging.ERROR: Fore.RED,
        logging.CRITICAL: Fore.RED + Back.WHITE + Style.BRIGHT,
    }

    def format(self, record):
        message = super().format(record)
        color = self.COLORS.get(record.levelno, Fore.WHITE)
        return f"{color}{message}{Style.RESET_ALL}"


class ScreenShareClient:
    def __init__(self, host: str = 'localhost', port: int = 8080, log_level: int = logging.CRITICAL + 1) -> None:
        self.host: str = host
        self.port: int = port
        self.socket: Optional[socket.socket] = None
        self.running: bool = False

        # Setup logging [DEFAULT: LOG NOTHING (CRITICAL + 1 = 51)]
        self.logger = logging.getLogger(__name__)
        self.logger.setLevel(log_level)

        # remove existing handlers
        self.logger.handlers.clear()

        # Only add handler if not logging nothing
        if log_level <= logging.CRITICAL:
            # Create console handler with color formatter
            console_handler = logging.StreamHandler()
            console_handler.setLevel(log_level)
            console_handler.setFormatter(ColorFormatter('%(levelname)s: %(message)s'))
            self.logger.addHandler(console_handler)
        else:
            # Add NullHandler for silent operation
            self.logger.addHandler(logging.NullHandler())

        # Colorama style
        self.C_GREEN: str = Fore.GREEN
        self.C_RED: str = Fore.RED
        self.C_YELLOW: str = Fore.YELLOW
        self.C_CYAN: str = Fore.CYAN
        self.C_WHITE: str = Fore.WHITE
        self.C_RESET: str = Style.RESET_ALL
        self.C_BOLD: str = Style.BRIGHT

        # Monitor settings -> use mss for detection
        self.displays: List[Dict[str, Any]] = self._detect_displays()
        self.total_monitors: int = len(self.displays)
        self.current_monitor: int = 1

        # Settings
        self.fps: int = 10
        self.show_mouse: bool = True
        self.quality: int = 100

        # Performance
        self.frame_count: int = 0
        self.start_time: float = 0.0
        self.last_status_time: float = 0.0

        # mss instance
        self.sct = mss.mss()

    def _detect_displays(self) -> List[Dict[str, Any]]:
        """
        Detect available displays using mss.

        Returns:
            List of display information dictionaries
        """
        displays: List[Dict[str, Any]] = []
        print(f"{self.C_CYAN}Detecting displays using mss...{self.C_RESET}")

        try:
            with mss.mss() as sct:
                monitors = sct.monitors
                print(f"{self.C_GREEN}Found {len(monitors) - 1} display(s) (excluding combined monitor):{self.C_RESET}")

                for i in range(1, len(monitors)):
                    monitor = monitors[i]
                    display_info: Dict[str, Any] = {
                        'id': i,
                        'x': monitor['left'],
                        'y': monitor['top'],
                        'width': monitor['width'],
                        'height': monitor['height'],
                        'name': f"Display {i}",
                        'is_primary': i == 1,
                        'monitor_number': i
                    }
                    displays.append(display_info)

                    primary_marker = f"{self.C_YELLOW} (Primary){self.C_RESET}" if i == 1 else ""
                    print(f"  {self.C_WHITE}Display {i}:{self.C_RESET} "
                          f"{self.C_CYAN}{monitor['width']}{self.C_RED}x{self.C_CYAN}{monitor['height']}{self.C_RESET} "
                          f"at {self.C_WHITE}({monitor['left']}, {monitor['top']})      {primary_marker}")

                self.logger.debug(f"Detected {len(displays)} displays via MSS")
                return displays

        except (AttributeError, KeyError) as e:
            print(f"{self.C_RED}MSS detection error: {e}{self.C_RESET}")
            print(f"{self.C_YELLOW}Falling back to screeninfo...{self.C_RESET}")
            return self._fallback_display_detection()

    def _fallback_display_detection(self) -> List[Dict[str, Any]]:
        """
        Fallback display detection using screeninfo.

        Returns:
            List of display information dictionaries
        """
        displays: List[Dict[str, Any]] = []

        try:
            monitors = screeninfo.get_monitors()
            self.logger.debug(f"Screeninfo returned {len(monitors)} monitors")

            if monitors:
                monitors.sort(key=lambda m: m.x)

                for i, monitor in enumerate(monitors):
                    is_primary = getattr(monitor, 'is_primary', i == 0)
                    display_info: Dict[str, Any] = {
                        'id': i + 1,
                        'x': monitor.x,
                        'y': monitor.y,
                        'width': monitor.width,
                        'height': monitor.height,
                        'name': f"Display {i + 1}",
                        'is_primary': is_primary,
                        'monitor_number': i + 1
                    }
                    displays.append(display_info)

                    primary_marker = f"{self.C_YELLOW} (Primary){self.C_RESET}" if is_primary else ""
                    print(f"  {self.C_WHITE}Display {i + 1}:{self.C_RESET} "
                          f"{self.C_CYAN}{monitor.width}{self.C_RED}x{self.C_CYAN}{monitor.height}{self.C_RESET} "
                          f"at {self.C_WHITE}({monitor.x}, {monitor.y}){primary_marker}")

                self.logger.debug(f"Detected {len(displays)} displays via screeninfo")
                return displays

        except (AttributeError, TypeError) as e:
            print(f"{self.C_RED}Screeninfo error: {e}{self.C_RESET}")

        return self._single_display_fallback()

    def _single_display_fallback(self) -> List[Dict[str, Any]]:
        """
        Ultimate fallback for single display.

        Returns:
            Single display information
        """
        print(f"{self.C_YELLOW}Using single display fallback{self.C_RESET}")
        return [{
            'id': 1,
            'x': 0,
            'y': 0,
            'width': 1920,
            'height': 1080,
            'name': "Primary Display",
            'is_primary': True,
            'monitor_number': 1
        }]

    def _capture_and_send(self) -> bool:
        """
        Capture screen and send frame to server.

        Returns:
            True if frame was sent successfully, False otherwise
        """
        if not self.displays or self.current_monitor > len(self.displays):
            self.logger.error(f"No display or invalid monitor number: {self.current_monitor}")
            return False

        display = self.displays[self.current_monitor - 1]
        self.logger.debug(f"Capturing from display {self.current_monitor}: {display['width']}x{display['height']}")

        try:
            frame = self._capture_frame(display)
            if frame is None or frame.size == 0:
                self.logger.error("Empty frame captured")
                return False

            mouse_x, mouse_y = self._get_mouse_position(display, frame.shape)
            self.logger.debug(f"Mouse position: ({mouse_x}, {mouse_y})")

            metadata = self._create_metadata(display, frame, mouse_x, mouse_y)
            success, frame_data = self._encode_frame(frame)

            if not success or not self.socket:
                return False

            self.logger.debug(f"Frame size: {len(frame_data)} bytes, Metadata size: {len(json.dumps(metadata))} bytes")
            return self._send_frame(metadata, frame_data)

        except (socket.error, ConnectionError) as e:
            self.logger.error(f"Connection lost: {e}")
            return False

        except (cv2.error, struct.error, json.JSONDecodeError) as e:
            self.logger.error(f"Data processing error: {e}")
            return False

        except Exception as e:
            self.logger.error(f"Unexpected capture error: {e}")
            return False

    def _capture_frame(self, display: Dict[str, Any]) -> Optional[np.ndarray]:
        """
        Capture frame from specified display.

        Args:
            display: Display information dictionary

        Returns:
            Captured frame as numpy array or None on failure
        """
        try:
            monitor_num = display.get('monitor_number', self.current_monitor)
            self.logger.debug(f"Capturing via MSS monitor {monitor_num}")
            screenshot = self.sct.grab(self.sct.monitors[monitor_num])
            img = Image.frombytes('RGB', screenshot.size, screenshot.bgra, 'raw', 'BGRX')
            frame = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
            self.logger.debug(f"Primary capture successful: {frame.shape[1]}x{frame.shape[0]}")
            return frame

        except (KeyError, IndexError, AttributeError) as e:
            self.logger.debug(f"Primary capture failed: {e}")
            return self._fallback_capture(display)

    def _fallback_capture(self, display: Dict[str, Any]) -> Optional[np.ndarray]:
        """
        Fallback capture methods.

        Args:
            display: Display information dictionary

        Returns:
            Captured frame or None if all methods fail
        """
        try:
            self.logger.debug("Attempting fallback capture via coordinates")
            monitor_dict = {
                "left": display['x'],
                "top": display['y'],
                "width": display['width'],
                "height": display['height']
            }
            screenshot = self.sct.grab(monitor_dict)
            img = Image.frombytes('RGB', screenshot.size, screenshot.bgra, 'raw', 'BGRX')
            frame = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
            self.logger.debug(f"Coordinate capture successful: {frame.shape[1]}x{frame.shape[0]}")
            return frame

        except (KeyError, AttributeError) as e:
            self.logger.debug(f"Coordinate capture failed: {e}")
            return self._ultimate_fallback_capture(display)

    def _ultimate_fallback_capture(self, display: Dict[str, Any]) -> Optional[np.ndarray]:
        """
        Ultimate fallback capture using PIL ImageGrab.

        Args:
            display: Display information dictionary

        Returns:
            Captured frame or None on failure
        """
        try:
            self.logger.debug("Attempting ultimate fallback via ImageGrab")
            full_desktop = ImageGrab.grab()

            left = max(0, display['x'])
            top = max(0, display['y'])
            right = min(full_desktop.width, display['x'] + display['width'])
            bottom = min(full_desktop.height, display['y'] + display['height'])

            self.logger.debug(f"Crop area: ({left}, {top}, {right}, {bottom})")

            if right > left and bottom > top:
                screenshot = full_desktop.crop((left, top, right, bottom))
                frame = cv2.cvtColor(np.array(screenshot), cv2.COLOR_RGB2BGR)
                self.logger.debug(f"ImageGrab capture successful: {frame.shape[1]}x{frame.shape[0]}")
                return frame
            else:
                self.logger.error(f"Invalid crop area: ({left}, {top}, {right}, {bottom})")
                return None

        except Exception as e:
            self.logger.error(f"Ultimate fallback failed: {e}")
            return None

    def _get_mouse_position(self, display: Dict[str, Any], frame_shape: Tuple[int, ...]) -> Tuple[int, int]:
        """
        Get mouse position relative to current display.

        Args:
            display: Display information dictionary
            frame_shape: Shape of the captured frame

        Returns:
            Tuple of (mouse_x, mouse_y) coordinates
        """
        mouse_x, mouse_y = 0, 0
        if self.show_mouse:
            try:
                mouse_x_virtual, mouse_y_virtual = pyautogui.position()
                mouse_x = mouse_x_virtual - display['x']
                mouse_y = mouse_y_virtual - display['y']

                mouse_x = max(0, min(mouse_x, frame_shape[1] - 1))
                mouse_y = max(0, min(mouse_y, frame_shape[0] - 1))
                self.logger.debug(f"Raw mouse: ({mouse_x_virtual}, {mouse_y_virtual}), "
                                  f"Relative: ({mouse_x}, {mouse_y})")
            except (AttributeError, TypeError, pyautogui.PyAutoGUIException) as e:
                self.logger.warning(f"Mouse position error: {e}")

        return mouse_x, mouse_y

    def _create_metadata(self, display: Dict[str, Any], frame: np.ndarray,
                         mouse_x: int, mouse_y: int) -> Dict[str, Any]:
        """
        Create metadata dictionary for frame.

        Args:
            display: Display information dictionary
            frame: Captured frame
            mouse_x: Mouse X coordinate
            mouse_y: Mouse Y coordinate

        Returns:
            Metadata dictionary
        """
        metadata = {
            'current_display': self.current_monitor,
            'total_displays': self.total_monitors,
            'display_resolution': f"{display['width']}x{display['height']}",
            'frame_resolution': f"{frame.shape[1]}x{frame.shape[0]}",
            'display_name': display['name'],
            'quality': self.quality,
            'mouse_x': mouse_x,
            'mouse_y': mouse_y,
            'show_mouse': self.show_mouse,
            'frame_number': self.frame_count,
            'timestamp': time.time(),
            'format': 'JPEG',
            'capture_method': 'mss'
        }
        self.logger.debug(f"Metadata created: {metadata}")
        return metadata

    def _encode_frame(self, frame: np.ndarray) -> Tuple[bool, Optional[bytes]]:
        """
        Encode frame as JPEG.

        Args:
            frame: Frame to encode

        Returns:
            Tuple of (success, encoded_frame_data)
        """
        encode_params = [cv2.IMWRITE_JPEG_QUALITY, self.quality]
        success_encode, encoded = cv2.imencode('.jpg', frame, encode_params)

        if not success_encode:
            self.logger.error("Frame encoding failed")
            return False, None

        frame_size = len(encoded.tobytes())
        self.logger.debug(f"Frame encoded successfully: {frame_size} bytes")
        return True, encoded.tobytes()

    def _send_frame(self, metadata: Dict[str, Any], frame_data: bytes) -> bool:
        """
        Send frame data and metadata to server.

        Args:
            metadata: Frame metadata
            frame_data: Encoded frame data

        Returns:
            True if frame was sent and acknowledged successfully
        """
        if not self.socket:
            return False

        metadata_json = json.dumps(metadata)
        metadata_bytes = metadata_json.encode('utf-8')

        self.socket.sendall(struct.pack("I", len(metadata_bytes)))
        self.socket.sendall(metadata_bytes)

        self.socket.sendall(struct.pack("I", len(frame_data)))
        self.socket.sendall(frame_data)

        ack = self._recv_line(2.0)
        if ack is None:
            self.logger.error("Server disconnected (no ACK)")
            return False

        self.logger.debug(f"Received ACK: {ack}")
        return ack and "OK" in ack

    def _recv_line(self, timeout: float = 3.0) -> Optional[str]:
        """
        Receive a line of text from socket.

        Args:
            timeout: Socket timeout in seconds

        Returns:
            Received line as string or None on timeout/error
        """
        if not self.socket:
            return None

        self.socket.settimeout(timeout)
        try:
            data = b""
            while True:
                chunk = self.socket.recv(1)
                if not chunk or chunk == b'\n':
                    break
                data += chunk
            result = data.decode('utf-8', errors='ignore')
            self.logger.debug(f"Received line: {result}")
            return result
        except socket.timeout:
            self.logger.debug("Socket timeout while receiving")
            return None
        except (socket.error, ConnectionError) as e:
            self.logger.debug(f"Socket error while receiving: {e}")
            return None
        finally:
            self.socket.settimeout(None)

    def _stream(self) -> None:
        """Main streaming loop."""
        self.running = True
        self.frame_count = 0
        self.start_time = time.time()
        self.last_status_time = time.time()
        frame_interval = 1.0 / self.fps
        last_frame_time = 0.0

        # Show streaming message only if logging at INFO level or higher
        if self.logger.level <= logging.INFO:
            print(f"{self.C_GREEN}Streaming started. Press Ctrl+C to stop.{self.C_RESET}\n")

        while self.running:
            try:
                current_time = time.time()
                self._check_server_commands()

                if current_time - last_frame_time < frame_interval:
                    time.sleep(0.001)
                    continue

                if self._capture_and_send():
                    self.frame_count += 1
                    last_frame_time = current_time
                    # Show periodic stats only if logging at INFO level or higher
                    if self.logger.level <= logging.INFO:
                        self._display_periodic_stats(current_time)
                else:
                    self.logger.error("Connection to server lost")
                    break

            except KeyboardInterrupt:
                self._handle_keyboard_interrupt()
                break
            except (socket.error, ConnectionError) as e:
                self.logger.error(f"Connection error: {e}")
                break
            except Exception as e:
                self.logger.error(f"Stream error: {e}")
                break

        # Spacer
        if self.logger.level <= logging.INFO:
            print()
            self._show_final_stats()

    def _check_server_commands(self) -> None:
        """Check for and process server commands."""
        try:
            if not self.socket:
                return

            self.socket.settimeout(0.01)
            data = self._recv_line(0.01)

            if data:
                self._process_server_command(data)

        except socket.timeout:
            pass
        finally:
            if self.socket:
                self.socket.settimeout(2.0)

    def _process_server_command(self, command: str) -> None:
        """
        Process server command.

        Args:
            command: Command string from server
        """
        if command == "STOP":
            self.logger.warning("Server requested stop")
            self.running = False
        elif command.startswith("SWITCH:"):
            self._process_switch_command(command)
        elif command == "TOGGLE_MOUSE":
            self.show_mouse = not self.show_mouse

            if self.logger.level <= logging.INFO:
                mouse_status_color = self.C_GREEN if self.show_mouse else self.C_YELLOW
                print(f"\n{self.C_CYAN}Mouse:{self.C_RESET} "
                      f"{mouse_status_color}{'Visible' if self.show_mouse else 'Hidden'}{self.C_RESET}")
            self.logger.debug(f"Mouse visibility toggled to: {'Visible' if self.show_mouse else 'Hidden'}")

    def _process_switch_command(self, command: str) -> None:
        """
        Process display switch command.

        Args:
            command: SWITCH: command string
        """
        try:
            monitor_num = int(command.split(":")[1])
            if 1 <= monitor_num <= self.total_monitors:
                if monitor_num != self.current_monitor:
                    self.current_monitor = monitor_num
                    display = self.displays[monitor_num - 1]
                    # Show switch message only if logging at INFO level or higher
                    if self.logger.level <= logging.INFO:
                        print(f"\n{self.C_GREEN}Switched to Display {monitor_num} "
                              f"({display['width']}{self.C_RED}x{self.C_CYAN}{display['height']}){self.C_RESET}")
                    self.logger.debug(f"Switched to display {monitor_num}")
            else:
                self.logger.error(f"Invalid display: {monitor_num}")
        except (ValueError, IndexError):
            self.logger.error("Invalid switch command")

    def _display_periodic_stats(self, current_time: float) -> None:
        """
        Display periodic statistics every 2 seconds.

        Args:
            current_time: Current timestamp
        """
        if current_time - self.last_status_time >= 2.0:
            elapsed = current_time - self.start_time
            fps = self.frame_count / elapsed if elapsed > 0 else 0

            # Color code FPS based on performance
            if fps > 15:
                fps_color = self.C_GREEN
            elif fps > 8:
                fps_color = self.C_YELLOW
            else:
                fps_color = self.C_RED

            display = self.displays[self.current_monitor - 1]
            print(f"\r{self.C_WHITE}Display {self.current_monitor}:{self.C_RESET} "
                  f"{self.C_CYAN}{display['width']}{self.C_RED}x{self.C_CYAN}{display['height']}{self.C_RESET} | "
                  f"{self.C_WHITE}FPS:{self.C_RESET} {fps_color}{fps:.1f}{self.C_RESET} | "
                  f"{self.C_WHITE}Frames:{self.C_RESET} {self.C_CYAN}{self.frame_count}{self.C_RESET}",
                  end="", flush=True)
            self.last_status_time = current_time

    def _handle_keyboard_interrupt(self) -> None:
        """Handle keyboard interrupt gracefully."""
        self.logger.warning("Client stopped by user")
        try:
            if self.socket:
                self.socket.sendall(b"STOP\n")
                self.logger.debug("Sent STOP signal to server")
        except (socket.error, ConnectionError) as e:
            self.logger.debug(f"Failed to send STOP signal: {e}")

    def _show_final_stats(self) -> None:
        """Display final session statistics."""
        elapsed = time.time() - self.start_time
        fps = self.frame_count / elapsed if elapsed > 0 else 0

        print(f"\n{self.C_CYAN}{'=' * 60}{self.C_RESET}")
        print(f"{self.C_YELLOW}SESSION COMPLETE{self.C_RESET}")
        print(f"{self.C_CYAN}{'=' * 60}{self.C_RESET}")
        print(f"{self.C_WHITE}Final display:{self.C_RESET} "
              f"{self.C_CYAN}{self.current_monitor}/{self.total_monitors}{self.C_RESET}")
        print(f"{self.C_WHITE}Total frames:{self.C_RESET} {self.C_GREEN}{self.frame_count}{self.C_RESET}")
        print(f"{self.C_WHITE}Duration:{self.C_RESET} {self.C_CYAN}{elapsed:.1f}s{self.C_RESET}")

        # Color code final FPS
        if fps > 15:
            fps_color = self.C_GREEN
        elif fps > 8:
            fps_color = self.C_YELLOW
        else:
            fps_color = self.C_RED

        print(f"{self.C_WHITE}Average FPS:{self.C_RESET} {fps_color}{fps:.1f}{self.C_RESET}")
        print(f"{self.C_CYAN}{'=' * 60}{self.C_RESET}")

    def _cleanup(self) -> None:
        """Cleanup resources."""
        self.running = False
        if self.socket:
            try:
                self.socket.close()
                self.logger.debug("Socket closed")
            except (socket.error, OSError) as e:
                self.logger.debug(f"Error closing socket: {e}")

        try:
            self.sct.close()
            self.logger.debug("MSS instance closed")
        except (AttributeError, Exception) as e:
            self.logger.debug(f"Error closing MSS: {e}")

        self.logger.warning("Client stopped")

    def start(self) -> None:
        """Start the client and connect to server."""
        self.logger.info(f"Connecting to {self.host}:{self.port}...")

        self.logger.debug(f"Log level: {logging.getLevelName(self.logger.level)}")
        self.logger.debug(f"Settings - FPS: {self.fps}, Quality: {self.quality}, Mouse: {self.show_mouse}")

        try:
            self.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.socket.settimeout(5)
            self.logger.debug("Attempting connection...")
            self.socket.connect((self.host, self.port))
            print(f"{self.C_GREEN}Connected{self.C_RESET}")

            data = self._recv_line()
            if data and "READY" in data:
                self._print_connection_info()
                self._stream()
            else:
                self.logger.error(f"Unexpected response: {data}")

        except (socket.error, ConnectionError) as e:
            # Always show connection failures
            print(f"{self.C_RED}Connection failed: {e}{self.C_RESET}")
            self.logger.error(f"Connection failed: {e}")
        except socket.timeout:
            print(f"{self.C_RED}Connection timeout{self.C_RESET}")
            self.logger.error("Connection timeout")
        except Exception as e:
            print(f"{self.C_RED}Connection failed: {e}{self.C_RESET}")
            self.logger.error(f"Connection failed: {e}")
        finally:
            self._cleanup()

    def _print_connection_info(self) -> None:
        """Print connection and display information."""
        print(f"\n{self.C_CYAN}{'=' * 60}{self.C_RESET}")
        print(f"{self.C_YELLOW}SCREEN SHARING CLIENT - MSS MULTI-MONITOR{self.C_RESET}")
        if self.logger.level <= logging.DEBUG:
            print(f"{self.C_YELLOW}[LOG LEVEL: {logging.getLevelName(self.logger.level)}]{self.C_RESET}")
        print(f"{self.C_CYAN}{'=' * 60}{self.C_RESET}")
        print(f"{self.C_WHITE}Displays:{self.C_RESET} {self.C_CYAN}{self.total_monitors}{self.C_RESET}")

        for display in self.displays:
            status = f"{self.C_YELLOW} [Primary]{self.C_RESET}" if display['is_primary'] else ""
            print(f"  {self.C_WHITE}Display {display['id']}:{self.C_RESET} "
                  f"{self.C_CYAN}{display['width']}{self.C_RED}x{self.C_CYAN}{display['height']}{self.C_RESET} "
                  f"at {self.C_WHITE}({display['x']}, {display['y']}){status}")

        print(f"\n{self.C_WHITE}Starting on:{self.C_RESET} {self.C_GREEN}Display {self.current_monitor}{self.C_RESET}")
        print(f"{self.C_WHITE}FPS:{self.C_RESET} {self.C_CYAN}{self.fps}{self.C_RESET}")
        print(f"{self.C_WHITE}Quality:{self.C_RESET} {self.C_CYAN}{self.quality}{self.C_RESET}")

        mouse_status_color = self.C_GREEN if self.show_mouse else self.C_YELLOW
        print(f"{self.C_WHITE}Mouse:{self.C_RESET} "
              f"{mouse_status_color}{'Visible' if self.show_mouse else 'Hidden'}{self.C_RESET}")

        print(f"{self.C_CYAN}{'=' * 60}{self.C_RESET}\n")


def parse_args() -> Dict[str, Any]:
    # Default: LOG NOTHING (CRITICAL + 1 = 51)
    _args = {
        'host': 'localhost',
        'port': 8080,
        'log_level': logging.CRITICAL + 1  # Default: log nothing
    }

    # Mapping from string log levels to logging constants
    log_level_map = {
        'silent': logging.CRITICAL + 1,  # Log nothing
        'debug': logging.DEBUG,
        'info': logging.INFO,
        'warning': logging.WARNING,
        'error': logging.ERROR,
        'critical': logging.CRITICAL,
    }

    for arg in sys.argv[1:]:
        if arg.startswith('--log-level=') or arg.startswith('-l='):
            level_str = arg.split('=')[1].lower()
            if level_str in log_level_map:
                _args['log_level'] = log_level_map[level_str]
            else:
                try:
                    # Try to parse as integer level
                    level_num = int(level_str)
                    if logging.DEBUG <= level_num <= logging.CRITICAL:
                        _args['log_level'] = level_num
                    elif level_num > logging.CRITICAL:
                        # Values > CRITICAL mean log nothing
                        _args['log_level'] = level_num
                    else:
                        print(f"{Fore.RED}Invalid log level number: {level_num}.{Style.RESET_ALL}")
                except ValueError:
                    print(
                        f"{Fore.RED}Invalid log level: {level_str}. Must be one of: {', '.join(log_level_map.keys())}{Style.RESET_ALL}")
        elif arg.startswith('--host='):
            _args['host'] = arg.split('=')[1]
        elif arg.startswith('--port='):
            try:
                _args['port'] = int(arg.split('=')[1])
            except ValueError:
                print(f"{Fore.RED}Invalid port number: {arg.split('=')[1]}{Style.RESET_ALL}")
        elif arg in ['-h', '--help']:
            print(f"{Fore.CYAN}Usage: python client.py [options]{Style.RESET_ALL}")
            print(f"{Fore.WHITE}Options:{Style.RESET_ALL}")
            print(f"  --host=HOST         Server hostname (default: localhost)")
            print(f"  --port=PORT         Server port (default: 8080)")
            print(f"  --log-level=LEVEL   Log level: silent, debug, info, warning, error, critical (default: silent)")
            print(f"  -l=LEVEL            Short form for log level")
            print(f"  -h, --help          Show this help message")
            print(f"\n{Fore.WHITE}Log levels:{Style.RESET_ALL}")
            print(f"  {Fore.CYAN}silent{Style.RESET_ALL}: {Fore.WHITE}No logging output (default){Style.RESET_ALL}")
            print(f"  {Fore.CYAN}debug{Style.RESET_ALL}: {Fore.YELLOW}Detailed debugging information{Style.RESET_ALL}")
            print(f"  {Fore.CYAN}info{Style.RESET_ALL}: {Fore.CYAN}General information{Style.RESET_ALL}")
            print(f"  {Fore.CYAN}warning{Style.RESET_ALL}: {Fore.YELLOW}Warning messages{Style.RESET_ALL}")
            print(f"  {Fore.CYAN}error{Style.RESET_ALL}: {Fore.RED}Error messages{Style.RESET_ALL}")
            print(
                f"  {Fore.CYAN}critical{Style.RESET_ALL}: {Fore.RED}{Style.BRIGHT}Critical errors only{Style.RESET_ALL}")
            sys.exit(0)

    return _args


if __name__ == "__main__":
    args = parse_args()

    client = ScreenShareClient(
        host=args['host'],
        port=args['port'],
        log_level=args['log_level']
    )
    client.start()
