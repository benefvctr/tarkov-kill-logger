import imageio_ffmpeg


from killlog.video import iter_frames


def test_iter_frames_file(tmp_path):
    clip = tmp_path / "clip.mp4"
    w = imageio_ffmpeg.write_frames(str(clip), (320, 180), fps=10, macro_block_size=1)
    w.send(None)
    for i in range(20):                      # 2 s of frames getting brighter
        w.send(bytes([i * 10]) * (320 * 180 * 3))
    w.close()
    frames = list(iter_frames(str(clip), fps=2))
    assert [round(t, 2) for t, _ in frames] == [0.0, 0.5, 1.0, 1.5]
    assert all(img.size == (1920, 1080) and img.mode == "RGB" for _, img in frames)
    assert frames[-1][1].getpixel((5, 5))[0] > frames[0][1].getpixel((5, 5))[0]


def test_iter_frames_start_offset(tmp_path):
    clip = tmp_path / "clip.mp4"
    w = imageio_ffmpeg.write_frames(str(clip), (320, 180), fps=10, macro_block_size=1)
    w.send(None)
    for i in range(30):
        w.send(bytes([i * 8]) * (320 * 180 * 3))
    w.close()
    frames = list(iter_frames(str(clip), fps=2, start_s=1, duration_s=1))
    assert [round(t, 2) for t, _ in frames] == [1.0, 1.5]
