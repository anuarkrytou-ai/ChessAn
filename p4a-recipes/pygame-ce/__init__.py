from os.path import join, isdir
import glob
import shutil

from pythonforandroid.recipe import CompiledComponentsPythonRecipe
from pythonforandroid.toolchain import current_directory


# Setup file for pygame-ce 2.5.8 on Android (SDL2), based on the module list
# in src_c/meson.build of the upstream release (the vendored
# buildconfig/Setup.Android.SDL2.in is stale for 2.5.x).
SETUP_TEMPLATE = """\
SDL = {sdl_includes} -D_REENTRANT -DSDL2 -lSDL2
FONT = {sdl_ttf_includes} -lSDL2_ttf
IMAGE = {sdl_image_includes} -lSDL2_image
MIXER = {sdl_mixer_includes} -lSDL2_mixer
SCRAP =
FREETYPE =
DEBUG =

base src_c/base.c $(SDL) $(DEBUG)
color src_c/color.c $(SDL) $(DEBUG)
constants src_c/constants.c $(SDL) $(DEBUG)
display src_c/display.c $(SDL) $(DEBUG)
event src_c/event.c $(SDL) $(DEBUG)
key src_c/key.c $(SDL) $(DEBUG)
mouse src_c/mouse.c $(SDL) $(DEBUG)
rect src_c/rect.c src_c/pgcompat_rect.c $(SDL) $(DEBUG)
rwobject src_c/rwobject.c $(SDL) $(DEBUG)
surface src_c/surface.c src_c/alphablit.c src_c/surface_fill.c src_c/simd_blitters_sse2.c src_c/simd_blitters_avx2.c src_c/simd_surface_fill_avx2.c src_c/simd_surface_fill_sse2.c $(SDL) $(DEBUG)
surflock src_c/surflock.c $(SDL) $(DEBUG)
time src_c/time.c $(SDL) $(DEBUG)
joystick src_c/joystick.c $(SDL) $(DEBUG)
draw src_c/draw.c $(SDL) $(DEBUG)
image src_c/image.c $(SDL) $(DEBUG)
transform src_c/transform.c src_c/rotozoom.c src_c/scale2x.c src_c/scale_mmx.c src_c/simd_transform_avx2.c src_c/simd_transform_sse2.c $(SDL) $(DEBUG)
mask src_c/mask.c src_c/bitmask.c $(SDL) $(DEBUG)
bufferproxy src_c/bufferproxy.c $(SDL) $(DEBUG)
pixelarray src_c/pixelarray.c $(SDL) $(DEBUG)
math src_c/math.c $(SDL) $(DEBUG)
pixelcopy src_c/pixelcopy.c $(SDL) $(DEBUG)
newbuffer src_c/newbuffer.c $(SDL) $(DEBUG)
system src_c/system.c $(SDL) $(DEBUG)
geometry src_c/geometry.c $(SDL) $(DEBUG)
window src_c/window.c $(SDL) $(DEBUG)
_render src_c/render.c $(SDL) $(DEBUG)
gfxdraw src_c/gfxdraw.c src_c/SDL_gfx/SDL_gfxPrimitives.c $(SDL) $(DEBUG)
_camera src_c/_camera.c $(SDL) $(DEBUG)
scrap src_c/scrap.c $(SDL) $(DEBUG)

imageext src_c/imageext.c $(SDL) $(IMAGE) $(DEBUG)
font src_c/font.c $(SDL) $(FONT) $(DEBUG)
mixer src_c/mixer.c $(SDL) $(MIXER) $(DEBUG)
mixer_music src_c/music.c $(SDL) $(MIXER) $(DEBUG)

_sdl2.sdl2 src_c/_sdl2/sdl2.c $(SDL) $(DEBUG) -Isrc_c
_sdl2.audio src_c/_sdl2/audio.c $(SDL) $(DEBUG) -Isrc_c
_sdl2.video src_c/_sdl2/video.c src_c/pgcompat.c $(SDL) $(DEBUG) -Isrc_c
_sdl2.mixer src_c/_sdl2/mixer.c $(SDL) $(MIXER) $(DEBUG) -Isrc_c
_sdl2.touch src_c/_sdl2/touch.c $(SDL) $(DEBUG) -Isrc_c
_sdl2.controller_old src_c/_sdl2/controller_old.c $(SDL) $(DEBUG) -Isrc_c
_sdl2.controller src_c/_sdl2/controller.c $(SDL) $(DEBUG) -Isrc_c
"""


class PygameCERecipe(CompiledComponentsPythonRecipe):
    version = '2.5.8'
    url = 'https://github.com/pygame-community/pygame-ce/archive/refs/tags/{version}.tar.gz'
    name = 'pygame-ce'
    site_packages_name = 'pygame'
    depends = ['sdl2', 'sdl2_image', 'sdl2_mixer', 'sdl2_ttf', 'setuptools']
    call_hostpython_via_targetpython = False
    install_in_hostpython = False
    hostpython_prerequisites = ['setuptools', 'cython==3.2.9']
    build_cmd = 'build'

    def _includes(self, arch, jni, recipe_name, jni_sub):
        res = []
        recipe = self.get_recipe(recipe_name, self.ctx)
        getter = getattr(recipe, 'get_include_dirs', None)
        if getter is not None:
            try:
                res.extend(getter(arch))
            except Exception:
                pass
        for sub in (join(jni, jni_sub, 'include'), join(jni, jni_sub)):
            if sub not in res:
                res.append(sub)
        return ' '.join('-I' + d for d in res if isdir(d))

    def prebuild_arch(self, arch):
        super().prebuild_arch(arch)
        with current_directory(self.get_build_dir(arch.arch)):
            jni = join(self.ctx.bootstrap.build_dir, 'jni')
            setup_file = SETUP_TEMPLATE.format(
                sdl_includes=(
                    '-I' + join(jni, 'SDL', 'include')
                    + ' -L' + join(self.ctx.bootstrap.build_dir, 'libs', str(arch))
                    + ' -L' + arch.ndk_lib_dir_versioned
                ),
                sdl_ttf_includes=self._includes(arch, jni, 'sdl2_ttf', 'SDL2_ttf').strip(),
                sdl_image_includes=self._includes(arch, jni, 'sdl2_image', 'SDL2_image').strip(),
                sdl_mixer_includes=self._includes(arch, jni, 'sdl2_mixer', 'SDL2_mixer').strip(),
            )
            with open('Setup', 'w') as setup:
                setup.write(setup_file)

    def install_python_package(self, arch, name=None, env=None, is_dir=True):
        with current_directory(self.get_build_dir(arch.arch)):
            build_dirs = sorted(glob.glob('build/lib.*'))
            if not build_dirs:
                raise RuntimeError('pygame-ce build/lib.* not found')
            dest = join(self.ctx.get_python_install_dir(arch.arch), 'pygame')
            shutil.copytree(join(build_dirs[0], 'pygame'), dest, dirs_exist_ok=True)
            for data in ('freesansbold.ttf', 'pygame_icon.bmp'):
                shutil.copy2(join('src_py', data), join(dest, data))

    def get_recipe_env(self, arch):
        env = super().get_recipe_env(arch)
        env['USE_SDL2'] = '1'
        env['PYGAME_CROSS_COMPILE'] = 'TRUE'
        env['PYGAME_ANDROID'] = 'TRUE'
        return env


recipe = PygameCERecipe()
