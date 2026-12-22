import sys
from overlay_app import main

if __name__ == "__main__":
    if "--capture" not in sys.argv:
        sys.argv.append("--capture")
    main()
