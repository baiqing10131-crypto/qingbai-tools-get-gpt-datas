"""Small original tray-and-download icon; generated locally, no external assets."""
import struct,zlib
from pathlib import Path


def png(size):
    rows=[]
    for y in range(size):
        row=bytearray()
        for x in range(size):
            a=x*64/size;b=y*64/size
            # Rounded teal tile, a white download arrow and backup tray.
            inside=6<=a<58 and 6<=b<58
            if inside:
                cx=min(max(a,15),49);cy=min(max(b,15),49)
                inside=(a-cx)**2+(b-cy)**2<=81
            color=(16,116,128,255) if inside else (0,0,0,0)
            if inside and ((29<=a<=35 and 16<=b<=34) or (30<=b<=42 and abs(a-32)<=42-b) or (17<=a<=22 and 38<=b<=49) or (42<=a<=47 and 38<=b<=49) or (17<=a<=47 and 45<=b<=50)):
                color=(245,255,255,255)
            row.extend(color)
        rows.append(b'\0'+row)
    def chunk(kind,data):return struct.pack('>I',len(data))+kind+data+struct.pack('>I',zlib.crc32(kind+data)&0xffffffff)
    return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',size,size,8,6,0,0,0))+chunk(b'IDAT',zlib.compress(b''.join(rows)))+chunk(b'IEND',b'')


def write_ico(path):
    sizes=(16,32,48,64,128,256);images=[png(s) for s in sizes]
    offset=6+16*len(sizes);entries=[]
    for size,data in zip(sizes,images):
        entries.append(struct.pack('<BBBBHHII',size%256,size%256,0,0,1,32,len(data),offset));offset+=len(data)
    Path(path).write_bytes(struct.pack('<HHH',0,1,len(sizes))+b''.join(entries)+b''.join(images))


def install(root,base):
    import tkinter as tk
    import base64,os
    if os.name=='nt':
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('Qingbai.CodexBackup')
    images=[tk.PhotoImage(master=root,data=base64.b64encode(png(s)).decode('ascii'),format='png') for s in (16,32,64)]
    root.iconphoto(True,*images);root._qingbai_icon_images=images
    icon=Path(base)/'assets/app.ico'
    if os.name=='nt' and icon.is_file():root.iconbitmap(default=str(icon))


if __name__=='__main__':write_ico(Path(__file__).resolve().parents[2]/'assets/app.ico')
