"""Точка входа для python-for-android / Buildozer.

На Windows игра по-прежнему запускается через chess_game.py (или ChessAn.exe),
на Android Buildozer запускает этот файл.
"""
from chess_game import main

if __name__ == "__main__":
    main()
