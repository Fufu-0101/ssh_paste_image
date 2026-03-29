#!/usr/bin/env python3
"""手工测试剪贴板图片读取"""
from main import get_clipboard_image_data


def test_clipboard():
    image_data, original_path = get_clipboard_image_data()
    if not image_data:
        print("未读取到图片，请先复制截图或图片文件")
        return

    print(f"读取成功: {len(image_data)} bytes")
    if original_path:
        print(f"来源文件: {original_path}")
    else:
        print("来源: 剪贴板位图/截图")


if __name__ == "__main__":
    test_clipboard()
