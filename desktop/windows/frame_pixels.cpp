// Exact packed BGRA -> 1920x1080 RGB for the two common downscales.
// Process on the calling thread without a full-resolution intermediate.
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <intrin.h>
#include <tmmintrin.h>

namespace {
using Byte = std::uint8_t;
constexpr int kPitch = 1920 * 3;

bool HasSsse3() {
  int regs[4];
  __cpuid(regs, 1);
  return (regs[2] & (1 << 9)) != 0;
}

inline __m128i Load(const Byte* p) {
  return _mm_loadu_si128(reinterpret_cast<const __m128i*>(p));
}

// Four source pixels cover three destination pixels. Horizontal weights
// are (3,1), (2,2), (1,3) over 4. Keep the sums unrounded for the next axis.
struct Row {
  __m128i first;  // R0 G0 B0 R1 G1 B1 R2 G2
  __m128i last;   // B2 in lane 0
};

inline Row Horizontal(const Byte* src) {
  const auto pixels = Load(src);
  const auto pairs = _mm_shuffle_epi8(pixels, _mm_setr_epi8(
      2, 6, 1, 5, 0, 4, 6, 10, 5, 9, 4, 8, 10, 14, 9, 13));
  const auto weights = _mm_setr_epi8(3, 1, 3, 1, 3, 1, 2, 2, 2, 2, 2, 2, 1, 3, 1, 3);
  const auto blue = _mm_shuffle_epi8(pixels, _mm_setr_epi8(
      8, 12, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1));
  return {_mm_maddubs_epi16(pairs, weights), _mm_maddubs_epi16(blue, _mm_set1_epi16(0x0301))};
}

inline __m128i Outer(__m128i a, __m128i b) {
  return _mm_add_epi16(_mm_add_epi16(a, b), _mm_slli_epi16(a, 1));
}

inline __m128i Middle(__m128i a, __m128i b) {
  return _mm_slli_epi16(_mm_add_epi16(a, b), 1);
}

inline __m128i RoundEven(__m128i sum) {
  // OpenCV's fractional INTER_AREA rounds ties to even. The maximum sum
  // is 255 * 16. Add 8 for an odd quotient, 7 for an even quotient.
  const auto odd = _mm_and_si128(_mm_srli_epi16(sum, 4), _mm_set1_epi16(1));
  return _mm_srli_epi16(_mm_add_epi16(_mm_add_epi16(sum, _mm_set1_epi16(7)), odd), 4);
}

inline void WriteThree(Byte* dst, __m128i first, __m128i last) {
  const auto rgb = _mm_packus_epi16(RoundEven(first), RoundEven(last));
  std::memcpy(dst, &rgb, 8);
  dst[8] = static_cast<Byte>(_mm_extract_epi16(rgb, 4));
}

void From1440(const Byte* src, std::ptrdiff_t stride, Byte* dst) {
  for (int y = 0; y < 1440; y += 4) {
    for (int x = 0; x < 2560; x += 4) {
      const auto p = src + y * stride + x * 4;
      const Row a = Horizontal(p);
      const Row b = Horizontal(p + stride);
      const Row c = Horizontal(p + 2 * stride);
      const Row d = Horizontal(p + 3 * stride);
      WriteThree(dst, Outer(a.first, b.first), Outer(a.last, b.last));
      WriteThree(dst + kPitch, Middle(b.first, c.first), Middle(b.last, c.last));
      WriteThree(dst + 2 * kPitch, Outer(d.first, c.first), Outer(d.last, c.last));
      dst += 9;
    }
    dst += 2 * kPitch;
  }
}

inline __m128i PairSums(const Byte* src) {
  const auto pairs = _mm_shuffle_epi8(Load(src), _mm_setr_epi8(
      2, 6, 1, 5, 0, 4, 3, 7, 10, 14, 9, 13, 8, 12, 11, 15));
  return _mm_maddubs_epi16(pairs, _mm_set1_epi8(1));
}

inline __m128i Average(const Byte* src, std::ptrdiff_t stride) {
  // OpenCV's integer 2x2 INTER_AREA uses (sum + 2) >> 2, including ties.
  const auto sum = _mm_add_epi16(PairSums(src), PairSums(src + stride));
  return _mm_srli_epi16(_mm_add_epi16(sum, _mm_set1_epi16(2)), 2);
}

void From2160(const Byte* src, std::ptrdiff_t stride, Byte* dst) {
  const auto drop_alpha = _mm_setr_epi8(
      0, 1, 2, 4, 5, 6, 8, 9, 10, 12, 13, 14, -1, -1, -1, -1);
  for (int y = 0; y < 2160; y += 2) {
    for (int x = 0; x < 3840; x += 8) {
      const auto p = src + y * stride + x * 4;
      const auto four = _mm_packus_epi16(Average(p, stride), Average(p + 16, stride));
      const auto rgb = _mm_shuffle_epi8(four, drop_alpha);
      std::memcpy(dst, &rgb, 12);
      dst += 12;
    }
  }
}
}  // namespace

extern "C" __declspec(dllexport) int NormalizeBgra1080V1(
    const Byte* src, int width, int height, std::ptrdiff_t stride, Byte* dst) {
  static const bool supported = HasSsse3();
  if (!supported || !src || !dst || stride < 4LL * width) return 0;
  if (width == 2560 && height == 1440) {
    From1440(src, stride, dst);
  } else if (width == 3840 && height == 2160) {
    From2160(src, stride, dst);
  } else {
    return 0;
  }
  return 1;
}
