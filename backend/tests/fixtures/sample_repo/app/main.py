import sys

from app import utils
from app.service import process


def main(argv):
    print(utils.slugify(argv[0]), process(None))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
