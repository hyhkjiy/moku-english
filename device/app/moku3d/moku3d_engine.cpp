// Native C++ 3D Liquid Moku soft renderer for MaixCAM2 (warm-paper #FAF6EE studio look).
// Zero per-frame heap allocations; continuous smooth transitions across all articulated parts and FX.

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>

#include "moku_rig.h"

namespace {

constexpr int MAX_W = 360;
constexpr int MAX_H = 300;
constexpr float kPi = 3.14159265358979323846f;
constexpr float kTwoPi = 6.28318530717958647692f;
constexpr float kDegToRad = 0.01745329251994329577f;

// Warm-paper palette (#FAF6EE)
constexpr uint8_t kBgR = 250, kBgG = 246, kBgB = 238;
constexpr uint8_t kShadOuterR = 232, kShadOuterG = 224, kShadOuterB = 208;
constexpr uint8_t kShadCoreR  = 216, kShadCoreG  = 206, kShadCoreB  = 190;
constexpr uint8_t kRimR = 24, kRimG = 25, kRimB = 28; // #18191C deep matte ink

// Static framebuffers (zero heap allocs per frame)
int32_t gDepth[MAX_W * MAX_H];
uint8_t gBodyMask[MAX_W * MAX_H];
uint8_t gSolidMask[MAX_W * MAX_H];

// Spring-damper jelly & smooth state transition weights
float gSquash = 1.0f;
float gSpring = 0.0f;
int   gPrevState = -1;

float gEarLift = 0.0f;
float gHandUp = 0.0f;
float gHandRub = 0.0f;
float gHandWork = 0.0f;
float gHandHold = 0.0f;
float gAngryMix = 0.0f;
float gHopEnv = 0.0f;
float gBlushMix = 0.0f;
float gDizzyMix = 0.0f;
float gWaveMix = 0.0f;
float gConfettiMix = 0.0f;
float gSleepMix = 0.0f;
float gSpeakMix = 0.0f;
float gCryMix = 0.0f;
float gConfusedMix = 0.0f;
float gHintMix = 0.0f;
float gCuriousMix = 0.0f;
float gMeltMix = 0.0f;
float gHugMix = 0.0f;
float gFlameUpMix = 0.0f;
float gPetMix = 0.0f;
float gOkNodMix = 0.0f;
float gPoseYawOff = 0.0f;
float gPosePitchOff = 0.0f;

constexpr int kFlagHoldTablet = 1;

// Bayer 4x4 ordered dither for soft shadow edges
constexpr uint8_t kBayer4[16] = {
     0,  8,  2, 10,
    12,  4, 14,  6,
     3, 11,  1,  9,
    15,  7, 13,  5,
};

inline uint8_t clamp_u8(int v) {
    return static_cast<uint8_t>(v < 0 ? 0 : (v > 255 ? 255 : v));
}

inline float lerpf(float a, float b, float t) {
    return a + (b - a) * t;
}

inline float smooth_step(float cur, float target, float k, float dt) {
    const float alpha = 1.0f - std::exp(-k * dt);
    return cur + (target - cur) * alpha;
}

inline void unpack_rgb565(uint16_t c, uint8_t& r, uint8_t& g, uint8_t& b) {
    r = static_cast<uint8_t>(((c >> 11) & 31) * 255 / 31);
    g = static_cast<uint8_t>(((c >> 5) & 63) * 255 / 63);
    b = static_cast<uint8_t>((c & 31) * 255 / 31);
}

inline void put_px(uint8_t* out, int idx, uint8_t r, uint8_t g, uint8_t b) {
    const int o = idx * 3;
    out[o] = r;
    out[o + 1] = g;
    out[o + 2] = b;
}

inline void blend_px(uint8_t* out, int idx, uint8_t r, uint8_t g, uint8_t b, float alpha) {
    const int o = idx * 3;
    const float inv = 1.0f - alpha;
    out[o]     = clamp_u8(static_cast<int>(out[o] * inv + r * alpha));
    out[o + 1] = clamp_u8(static_cast<int>(out[o + 1] * inv + g * alpha));
    out[o + 2] = clamp_u8(static_cast<int>(out[o + 2] * inv + b * alpha));
}

}  // namespace

extern "C" {

struct Moku3DParams {
    int state;           // 0=Idle,1=Happy,2=Listening,3=Working,4=Angry,5=Dizzy,6=Sleepy,7=Sleeping,8=Waking
    int mood_fx;         // 0=none, 1=confetti, 2=blush, 3=bow, 4=video_call, 5=speaking, 6=cry, 7=confused,
                         // 8=hint, 9=curious, 10=melt, 11=hug, 12=flame_up, 13=petting, 14=ok_nod
    float time_s;        // monotonic seconds
    float state_age_s;   // seconds in current state
    float dt_s;          // clamped 0.001..0.06
    float yaw;           // radians (360 deg supported)
    float pitch;         // radians
    float shear;         // horizontal jelly shear (-6..+6)
    float voice_level;   // 0..1 audio energy
    float poke_impulse;  // one-shot spring velocity impulse (e.g. -3.8 on tap)
    float flame_scale;   // <=0.05 defaults to 1.0; streak-based soul flame height (0.4..1.7)
    int flags;           // bitmask: 1 = kFlagHoldTablet
};

void moku3d_reset() {
    gSquash = 1.0f;
    gSpring = 0.0f;
    gPrevState = -1;
    gEarLift = 0.0f;
    gHandUp = 0.0f;
    gHandRub = 0.0f;
    gHandWork = 0.0f;
    gHandHold = 0.0f;
    gAngryMix = 0.0f;
    gHopEnv = 0.0f;
    gBlushMix = 0.0f;
    gDizzyMix = 0.0f;
    gWaveMix = 0.0f;
    gConfettiMix = 0.0f;
    gSleepMix = 0.0f;
    gSpeakMix = 0.0f;
    gCryMix = 0.0f;
    gConfusedMix = 0.0f;
    gHintMix = 0.0f;
    gCuriousMix = 0.0f;
    gMeltMix = 0.0f;
    gHugMix = 0.0f;
    gFlameUpMix = 0.0f;
    gPetMix = 0.0f;
    gOkNodMix = 0.0f;
    gPoseYawOff = 0.0f;
    gPosePitchOff = 0.0f;
}

void moku3d_render_rgb888(uint8_t* out_rgb, int width, int height, const Moku3DParams* p) {
    if (!out_rgb || !p || width <= 0 || height <= 0) {
        return;
    }
    if (width > MAX_W) width = MAX_W;
    if (height > MAX_H) height = MAX_H;

    const int nPix = width * height;
    const int rawState = (p->state >= 0 && p->state < static_cast<int>(MokuState::Count)) ? p->state : 0;
    const MokuState petState = static_cast<MokuState>(rawState);
    const int moodFx = p->mood_fx;
    const int flags = p->flags;
    const bool wantMelt = (moodFx == 10);
    const bool asleep = (petState == MokuState::Sleeping) && !wantMelt;
    const bool holdTablet = ((moodFx == 4) || ((flags & kFlagHoldTablet) != 0)) && !asleep && !wantMelt;
    const float rawFlameScale = (p->flame_scale <= 0.05f) ? 1.0f : p->flame_scale;
    const float baseFlameScale = std::max(0.4f, std::min(1.7f, rawFlameScale));

    const float age = std::max(0.0f, p->state_age_s);
    const float t = p->time_s;
    const float dt = std::max(0.001f, std::min(0.06f, p->dt_s));
    const float voice = std::max(0.0f, std::min(1.0f, p->voice_level));

    // Anticipation / follow-through spring impulse on every state change
    if (gPrevState != -1 && rawState != gPrevState) {
        switch (petState) {
            case MokuState::Happy:    gSpring -= 1.85f; break;
            case MokuState::Angry:    gSpring -= 2.75f; break;
            case MokuState::Waking:   gSpring += 1.95f; break;
            case MokuState::Sleeping: gSpring -= 1.25f; break;
            case MokuState::Dizzy:    gSpring -= 1.45f; break;
            default:                  gSpring -= 0.90f; break;
        }
    }
    gPrevState = rawState;

    // One-shot poke impulse
    if (p->poke_impulse != 0.0f) {
        gSpring += p->poke_impulse;
    }

    // Smooth continuous blend weights between states & FX
    const bool wantHappy = (petState == MokuState::Happy);
    const bool wantListen = (petState == MokuState::Listening);
    const bool wantWork = (petState == MokuState::Working);
    const bool wantAngry = (petState == MokuState::Angry);
    const bool wantDizzy = (petState == MokuState::Dizzy);
    const bool wantSleepy = (petState == MokuState::Sleepy);
    const bool wantWake = (petState == MokuState::Waking);

    const bool wantSpeak = (moodFx == 5) && !asleep && !wantMelt;
    const bool wantCry = (moodFx == 6) && !asleep && !wantMelt;
    const bool wantConfused = (moodFx == 7) && !asleep && !wantMelt;
    const bool wantHint = (moodFx == 8) && !asleep && !wantMelt;
    const bool wantCurious = (moodFx == 9) && !asleep && !wantMelt;
    const bool wantHug = (moodFx == 11) && !asleep && !wantMelt;
    const bool wantFlameUp = (moodFx == 12) && !asleep && !wantMelt;
    const bool wantPet = (moodFx == 13) && !asleep && !wantMelt;
    const bool wantOkNod = (moodFx == 14) && !asleep && !wantMelt;
    const bool wantBlush = (moodFx == 2 || wantHug || wantPet) && !asleep && !wantMelt;

    const float handUpTarget =
        (((wantHappy && moodFx != 2 && !wantHug && !wantPet) || wantWake || wantFlameUp) ? 1.0f :
         (moodFx == 2 ? 0.36f : 0.0f));

    gEarLift     = smooth_step(gEarLift,     (wantListen && !wantSpeak) ? 1.0f : 0.0f, 9.0f, dt);
    gHandUp      = smooth_step(gHandUp,      handUpTarget, 10.0f, dt);
    gHandRub     = smooth_step(gHandRub,     (wantSleepy && !wantCry) ? 1.0f : 0.0f, 9.5f, dt);
    gHandWork    = smooth_step(gHandWork,    wantWork ? 1.0f : 0.0f, 10.0f, dt);
    gHandHold    = smooth_step(gHandHold,    holdTablet ? 1.0f : 0.0f, 9.5f, dt);
    gAngryMix    = smooth_step(gAngryMix,    wantAngry ? 1.0f : 0.0f, 7.5f, dt);
    gHopEnv      = smooth_step(gHopEnv,      ((wantHappy && moodFx != 3 && !wantPet && !wantHug) || wantFlameUp) ? 1.0f : 0.0f, 8.0f, dt);
    gBlushMix    = smooth_step(gBlushMix,    wantBlush ? 1.0f : 0.0f, 7.5f, dt);
    gDizzyMix    = smooth_step(gDizzyMix,    wantDizzy ? 1.0f : 0.0f, 8.0f, dt);
    gWaveMix     = smooth_step(gWaveMix,     (wantListen && !wantSpeak) ? 1.0f : 0.0f, 8.0f, dt);
    gConfettiMix = smooth_step(gConfettiMix, (moodFx == 1) ? 1.0f : 0.0f, 7.0f, dt);
    gSleepMix    = smooth_step(gSleepMix,    asleep ? 1.0f : 0.0f, 6.5f, dt);
    gSpeakMix    = smooth_step(gSpeakMix,    wantSpeak ? 1.0f : 0.0f, 10.0f, dt);
    gCryMix      = smooth_step(gCryMix,      wantCry ? 1.0f : 0.0f, 8.5f, dt);
    gConfusedMix = smooth_step(gConfusedMix, wantConfused ? 1.0f : 0.0f, 8.5f, dt);
    gHintMix     = smooth_step(gHintMix,     wantHint ? 1.0f : 0.0f, 8.5f, dt);
    gCuriousMix  = smooth_step(gCuriousMix,  wantCurious ? 1.0f : 0.0f, 9.0f, dt);
    gMeltMix     = smooth_step(gMeltMix,     wantMelt ? 1.0f : 0.0f, 5.5f, dt);
    gHugMix      = smooth_step(gHugMix,      wantHug ? 1.0f : 0.0f, 8.5f, dt);
    gFlameUpMix  = smooth_step(gFlameUpMix,  wantFlameUp ? 1.0f : 0.0f, 7.5f, dt);
    gPetMix      = smooth_step(gPetMix,      wantPet ? 1.0f : 0.0f, 8.0f, dt);
    gOkNodMix    = smooth_step(gOkNodMix,    wantOkNod ? 1.0f : 0.0f, 9.5f, dt);

    // Smooth posture personality tilts
    float targetYawOff = 0.0f;
    float targetPitchOff = 0.0f;
    if (moodFx == 3) {
        const float bp = std::min(1.0f, age / 1.5f);
        targetPitchOff = 0.32f * std::sin(bp * kPi);
    } else if (wantPet) {
        // Gentle purring sway while being petted
        targetYawOff = 0.16f * std::sin(t * 3.8f);
        targetPitchOff = 0.06f + 0.04f * std::sin(t * 7.6f);
    } else if (wantHug) {
        // Warm welcoming lean forward
        targetPitchOff = 0.12f;
        targetYawOff = 0.10f * std::sin(t * 2.5f);
    } else if (wantConfused) {
        // Playful quizzical head tilt
        targetYawOff = 0.28f * (0.65f + 0.35f * std::sin(t * 2.0f));
        targetPitchOff = 0.08f;
    } else if (wantCurious) {
        // Lean in curiously (toward right-side tablet in Omni)
        targetPitchOff = 0.18f;
        targetYawOff = holdTablet ? -0.18f : (0.14f * std::sin(t * 2.2f));
    } else if (wantOkNod) {
        // Crisp double nod confirmation
        const float np = std::min(1.0f, age / 1.1f);
        targetPitchOff = 0.20f * std::fabs(std::sin(np * kTwoPi));
    } else if (wantHint) {
        targetPitchOff = -0.05f + 0.05f * std::sin(t * 3.4f);
        targetYawOff = 0.08f * std::sin(t * 1.8f);
    } else if (wantCry) {
        targetPitchOff = 0.18f;
        targetYawOff = 0.05f * std::sin(t * 14.0f);
    } else if (wantSpeak) {
        // Expressive speaking nod synced to cadence & voice
        targetPitchOff = (0.04f + voice * 0.09f) * std::sin(t * 6.5f);
        targetYawOff = 0.06f * std::sin(t * 2.4f);
    } else if (moodFx == 2 && !asleep) {
        // Shy side turn + gentle wiggle
        targetYawOff = 0.24f * std::sin(t * 2.2f);
        targetPitchOff = 0.04f;
    } else if (wantAngry) {
        // Assertive forward lean
        targetPitchOff = 0.14f;
        targetYawOff = 0.08f * std::sin(t * 26.0f);
    } else if (wantListen) {
        targetYawOff = -0.07f;
    } else if (wantSleepy) {
        targetPitchOff = 0.10f;
    }
    gPoseYawOff = smooth_step(gPoseYawOff, targetYawOff, 7.0f, dt);
    gPosePitchOff = smooth_step(gPosePitchOff, targetPitchOff, 7.0f, dt);

    // Smooth jump envelope + breathing + voice bounce + angry puff-up + melt puddle
    const float hopAmp = (moodFx == 1) ? 8.2f : (wantFlameUp ? 9.0f : 6.4f);
    const float hop = gHopEnv * std::fabs(std::sin(age * (wantFlameUp ? 5.2f : 4.33f))) * hopAmp;
    const float voiceBounce = (wantListen || wantHappy || wantSpeak)
        ? (voice * (wantSpeak ? 0.058f : 0.048f) * std::sin(t * (wantSpeak ? 16.0f : 14.0f)))
        : 0.0f;
    const float angryPulse = gAngryMix * (0.045f * std::sin(t * 22.0f) + 0.05f);
    const float crySob = gCryMix * (0.032f * std::sin(t * 11.0f));
    const float petPurr = gPetMix * (0.045f * std::sin(t * 5.8f) - 0.04f);
    const float flatSquash = lerpf(1.0f, 0.42f, gSleepMix);
    const float baseSquash = lerpf(flatSquash, 0.35f, gMeltMix);
    const float aliveFactor = std::max(0.0f, 1.0f - gSleepMix - gMeltMix);
    const float meltBreath = gMeltMix * (0.022f * std::sin(t * 1.9f));
    const float breathTarget = baseSquash + meltBreath +
        aliveFactor * (0.036f * std::sin(t * 3.8f) + hop * 0.012f + voiceBounce + angryPulse + crySob + petPurr);

    gSpring += ((breathTarget - gSquash) * 92.0f - gSpring * 12.5f) * dt;
    gSquash = std::max(0.28f, std::min(1.44f, gSquash + gSpring * dt));
    const float spread = 1.0f / std::sqrt(gSquash);

    // Grumpy stomp micro-shake when angry; tiny shiver when crying
    const float angryShake = gAngryMix * 1.45f * std::sin(t * 31.0f);
    const float cryShake = gCryMix * 0.48f * std::sin(t * 24.0f);
    const float yaw = p->yaw + gPoseYawOff;
    const float pitch = p->pitch + gPosePitchOff;
    const float c = std::cos(yaw), s = std::sin(yaw);
    const float lift = std::cos(pitch), tilt = std::sin(pitch);

    const float scale = std::min(static_cast<float>(width) / 76.0f, static_cast<float>(height) / 65.0f);
    const float cx = width * 0.50f;
    const float cy = height * 0.85f;
    const float shear = std::max(-7.0f, std::min(7.0f, p->shear + angryShake + cryShake));

    // Clear buffers to warm paper #FAF6EE
    for (int i = 0; i < nPix; ++i) {
        put_px(out_rgb, i, kBgR, kBgG, kBgB);
        gDepth[i] = INT32_MIN;
        gBodyMask[i] = 0;
        gSolidMask[i] = 0;
    }

    // Soft elliptical Bayer-dithered contact shadow under Moku's feet
    {
        const float airScale = std::max(0.45f, 1.0f - hop * 0.045f);
        const float rx = (15.5f * spread * airScale) * scale;
        const float ry = (4.6f * spread * airScale) * scale;
        const float scx = cx + shear * 0.4f;
        const float scy = cy + 2.5f;
        const int x0 = std::max(0, static_cast<int>(std::floor(scx - rx)));
        const int x1 = std::min(width - 1, static_cast<int>(std::ceil(scx + rx)));
        const int y0 = std::max(0, static_cast<int>(std::floor(scy - ry)));
        const int y1 = std::min(height - 1, static_cast<int>(std::ceil(scy + ry)));
        for (int y = y0; y <= y1; ++y) {
            const float dy = (y - scy) / std::max(1.0f, ry);
            for (int x = x0; x <= x1; ++x) {
                const float dx = (x - scx) / std::max(1.0f, rx);
                const float dist2 = dx * dx + dy * dy;
                if (dist2 > 1.0f) continue;
                const uint8_t bayer = kBayer4[((y & 3) << 2) | (x & 3)];
                const int idx = y * width + x;
                if (dist2 < 0.44f && bayer < 14) {
                    put_px(out_rgb, idx, kShadCoreR, kShadCoreG, kShadCoreB);
                } else if (dist2 < 0.78f && bayer < 11) {
                    put_px(out_rgb, idx, kShadOuterR, kShadOuterG, kShadOuterB);
                } else if (bayer < 6) {
                    put_px(out_rgb, idx, kShadOuterR, kShadOuterG, kShadOuterB);
                }
            }
        }
    }

    bool drawingBody = false;
    bool markOutline = true;

    auto project = [&](float x, float y, float z, uint8_t r, uint8_t g, uint8_t b, bool face, int radius, float alpha = 1.0f) {
        const float h = z / 32.0f;
        x = x * spread + shear * h * h;
        y *= spread;
        z = z * gSquash + hop;
        const float front = s * x + c * y;
        const int px = static_cast<int>(std::lround(cx + scale * (c * x - s * y)));
        const int py = static_cast<int>(std::lround(cy + scale * (front * tilt - z * lift)));
        if (px < radius || px >= width - radius || py < radius || py >= height - radius) {
            return;
        }
        const int32_t depth = static_cast<int32_t>(std::lround((front * lift + z * tilt) * 96.0f));
        const int r2 = radius * radius + (radius >= 2 ? 1 : 0);
        for (int dy = -radius; dy <= radius; ++dy) {
            for (int dx = -radius; dx <= radius; ++dx) {
                const int d2 = dx * dx + dy * dy;
                if (d2 > r2) continue;
                const int i = (py + dy) * width + (px + dx);
                if (face) {
                    if (gBodyMask[i]) {
                        if (alpha >= 0.99f) put_px(out_rgb, i, r, g, b);
                        else blend_px(out_rgb, i, r, g, b, alpha);
                    }
                } else {
                    const int32_t dz = depth - d2 * 6;
                    if (dz > gDepth[i]) {
                        put_px(out_rgb, i, r, g, b);
                        gDepth[i] = dz;
                        gBodyMask[i] = drawingBody ? 1 : 0;
                        if (markOutline) gSolidMask[i] = 1;
                    }
                }
            }
        }
    };

    // Draw 10-part voxel rig with smooth morphing & color crossfade
    const bool useHappyFootStep = (gHopEnv > 0.08f || gPetMix > 0.12f || gFlameUpMix > 0.10f);
    constexpr size_t kVoxelCount = sizeof(voxels) / sizeof(Voxel);
    for (size_t vi = 0; vi < kVoxelCount; ++vi) {
        const auto& v = voxels[vi];
        const Part part = v.part;
        drawingBody = (part == Part::Body);
        if (gSleepMix > 0.85f && gMeltMix < 0.15f && part > Part::EarR) continue;
        // Skip duplicate FlameAngry mesh — smoothly crossfade FlameBlue RGB instead!
        if (part == Part::FlameAngry) continue;
        if (part == Part::HoloKbd && gHandWork < 0.08f) continue;

        float x = v.x - 18.5f;
        float y = v.y - 18.5f;
        float z = v.z;

        // Articulated ears (EarL xc in [-8.5,-3.5], EarR xc in [3.5,8.5], z in [34,40])
        bool isStretchedEar = false;
        if (part == Part::EarL || part == Part::EarR) {
            const float sign = (part == Part::EarR) ? 1.0f : -1.0f;
            const float d = std::max(0.0f, z - 34.0f);

            // Listening: radar EarR stretches up; EarL perks slightly
            if (part == Part::EarR && gEarLift > 0.02f && z > 33.4f) {
                isStretchedEar = true;
                const float earAmt = gEarLift * (0.85f + voice * 0.35f);
                z += (z - 33.4f) * earAmt;
            } else if (part == Part::EarL && gEarLift > 0.02f && d > 0.0f) {
                z += d * 0.18f * gEarLift;
                x -= d * 0.12f * gEarLift;
            }

            // Cry / Melt: droop both ears outward and downward
            const float droopMix = std::min(1.0f, gCryMix + gMeltMix * 1.15f);
            if (droopMix > 0.02f && d > 0.0f) {
                x += sign * d * 0.62f * droopMix;
                z -= d * 0.68f * droopMix;
            }

            // Confused: asymmetric ears (right perks up, left flops sideways)
            if (gConfusedMix > 0.02f && d > 0.0f) {
                if (part == Part::EarR) {
                    z += d * 0.32f * gConfusedMix;
                    x += sign * d * 0.10f * gConfusedMix;
                } else {
                    x += sign * d * 0.56f * gConfusedMix;
                    z -= d * 0.52f * gConfusedMix;
                }
            }

            // Curious / FlameUp / Hint: both ears perk eagerly with a tiny wiggle
            const float perkMix = std::min(1.0f, gCuriousMix + gFlameUpMix * 0.85f + gHintMix * 0.45f);
            if (perkMix > 0.02f && d > 0.0f) {
                isStretchedEar = true;
                const float wig = std::sin(t * 10.5f + (part == Part::EarL ? 0.0f : kPi)) * 0.12f * gCuriousMix;
                z += d * (0.42f * perkMix + wig);
                x += sign * d * 0.06f * perkMix;
            }

            // Petting: soft relaxed fold outward
            if (gPetMix > 0.02f && d > 0.0f) {
                x += sign * d * 0.44f * gPetMix;
                z -= d * 0.34f * gPetMix;
            }

            // Angry: pinned back & tilted outward sharply
            if (gAngryMix > 0.02f && d > 0.0f) {
                x += sign * d * 0.30f * gAngryMix;
                y -= d * 0.25f * gAngryMix;
                z -= d * 0.20f * gAngryMix;
            }
        }

        // Articulated feet (FootL xc in [-12.5,-6.5], FootR xc in [6.5,12.5], z in [1,3])
        if (part == Part::FootL || part == Part::FootR) {
            const bool isLeft = (part == Part::FootL);
            const float sign = isLeft ? -1.0f : 1.0f;
            const float phase = isLeft ? 0.0f : kPi;
            if (gAngryMix > 0.02f) {
                // Angry stomp synchronized with fists
                z += 3.1f * gAngryMix * std::fabs(std::sin(t * 16.0f + phase));
                y += 1.4f * gAngryMix * std::sin(t * 16.0f + phase);
            }
            if (useHappyFootStep) {
                const float stepMix = std::max(gHopEnv, std::max(gPetMix * 0.7f, gFlameUpMix));
                const float stepFreq = (gFlameUpMix > 0.2f) ? 13.5f : 10.5f;
                z += 1.9f * stepMix * std::fabs(std::sin(t * stepFreq + phase));
                y += 0.9f * stepMix * std::sin(t * stepFreq + phase);
            }
            if (gSpeakMix > 0.04f) {
                z += (0.55f + 0.65f * voice) * gSpeakMix * std::fabs(std::sin(t * 7.2f + phase));
            }
            if (gMeltMix > 0.02f) {
                // Soft puddle sprawl
                x += sign * 2.2f * gMeltMix;
                y += 1.2f * gMeltMix;
            }
        }

        // Smooth hand articulation (avoid clobbering HandR when holding the Omni tablet!)
        if (part == Part::HandL || part == Part::HandR) {
            const bool isRight = (part == Part::HandR);
            const bool rightLocked = isRight && (gHandHold > 0.45f);
            if (gHandWork > 0.02f && !rightLocked) {
                y += 5.4f * gHandWork;
                z -= (5.4f + std::sin(t * 18.0f + (isRight ? 0.0f : kPi))) * gHandWork;
            }
            if (gHandUp > 0.02f && !rightLocked) {
                z += 9.5f * gHandUp;
            }
            if (gHandRub > 0.02f && !isRight) {
                z += (6.4f + 0.8f * std::sin(t * 7.0f)) * gHandRub;
            }
            if (gHandHold > 0.02f && isRight) {
                // Reach outward to hold the video-call tablet on Moku's right
                x += 3.4f * gHandHold;
                y += 4.2f * gHandHold;
                z += (4.4f + 0.5f * std::sin(t * 3.0f)) * gHandHold;
            }
            if (gAngryMix > 0.02f && !rightLocked) {
                // Grumpy stomping fists
                z += 2.6f * gAngryMix * std::fabs(std::sin(t * 16.0f + (isRight ? kPi : 0.0f)));
            }
            if (gSpeakMix > 0.02f && !rightLocked) {
                // Lively conversational hand gestures
                const float gAmp = 2.0f + voice * 3.8f;
                z += gSpeakMix * (2.2f + gAmp * std::fabs(std::sin(t * 7.5f + (isRight ? kPi : 0.0f))));
                y += gSpeakMix * (1.8f + 1.2f * std::sin(t * 5.0f + (isRight ? 0.5f : 0.0f)));
            }
            if (gCryMix > 0.02f && !rightLocked) {
                // Raised hands wiping tears near face
                z += (5.8f + 0.8f * std::sin(t * 9.0f + (isRight ? kPi : 0.0f))) * gCryMix;
                y += 2.0f * gCryMix;
            }
            if (gConfusedMix > 0.02f) {
                if (isRight && !rightLocked) {
                    z += (6.0f + 0.5f * std::sin(t * 4.0f)) * gConfusedMix;
                    x -= 1.0f * gConfusedMix;
                } else if (!isRight && rightLocked) {
                    z += (6.0f + 0.5f * std::sin(t * 4.0f)) * gConfusedMix;
                    x += 1.0f * gConfusedMix;
                }
            }
            if (gHintMix > 0.02f && (!isRight || !rightLocked)) {
                const bool gestureHand = holdTablet ? !isRight : isRight;
                if (gestureHand) {
                    z += (8.0f + 1.0f * std::sin(t * 5.2f)) * gHintMix;
                    y += 1.8f * gHintMix;
                }
            }
            if (gHugMix > 0.02f && !rightLocked) {
                // Open arms forward for a hug
                x += (isRight ? 2.6f : -2.6f) * gHugMix;
                y += 4.8f * gHugMix;
                z += (4.4f + 0.6f * std::sin(t * 3.5f)) * gHugMix;
            }
            if (gOkNodMix > 0.02f) {
                const bool gestureHand = holdTablet ? !isRight : isRight;
                if (gestureHand) {
                    z += (4.8f + 1.2f * std::sin(t * 6.0f)) * gOkNodMix;
                }
            }
            if (gPetMix > 0.02f && !rightLocked) {
                z += (2.4f + 0.8f * std::sin(t * 5.0f)) * gPetMix;
            }
            if (gMeltMix > 0.02f) {
                // Soft limp arms sprawling outward
                x += (isRight ? 2.8f : -2.8f) * gMeltMix;
                y += 1.0f * gMeltMix;
                z -= 2.2f * gMeltMix;
            }
        }

        // Chest soul flame (FlameBlue real coords: xc in [-2.5,2.5], yc in [12.5,15.5], z in [9,17])
        bool isFlameVoxel = (part == Part::FlameBlue);
        float flameHeightScale = baseFlameScale;
        if (isFlameVoxel) {
            constexpr float kFlamePivotZ = 10.0f;
            flameHeightScale = baseFlameScale * (1.0f + 0.30f * gFlameUpMix + 0.18f * gAngryMix - 0.45f * gMeltMix);
            flameHeightScale = std::max(0.38f, std::min(1.65f, flameHeightScale));
            const float dz = z - kFlamePivotZ;
            const float freq = lerpf(6.0f, 18.0f, std::max(gAngryMix, gFlameUpMix));
            const float amp = lerpf(0.14f, 0.30f, std::max(gAngryMix, gFlameUpMix));
            const float sway = std::sin(t * freq + dz * 0.35f) * std::max(0.0f, dz) * amp;
            x += sway;
            z = kFlamePivotZ + dz * flameHeightScale;
            z += gAngryMix * 1.1f * std::fabs(std::sin(t * 14.0f));
            z += gFlameUpMix * 1.6f * std::fabs(std::sin(t * 12.0f));
            if (gMeltMix > 0.1f) {
                z -= 0.4f * gMeltMix * std::sin(t * 8.0f);
            }
        }
        if (part == Part::HoloKbd) {
            z -= (v.y - 36.5f) * 0.55f;
        }

        const float light = ((c * v.nx - s * v.ny) * -0.50f + (s * v.nx + c * v.ny) * 0.48f + v.nz * 0.72f) / 127.0f;
        const bool isEmissive = isFlameVoxel;
        const float shade = isEmissive ? 1.12f : (1.03f + 0.16f * light);

        float rf = v.r * shade;
        float gf = v.g * shade;
        float bf = v.b * shade;

        // Smooth cyan -> crimson-orange (angry) / cyan-gold (flame_up) / dim flicker (melt)
        if (isFlameVoxel) {
            if (gAngryMix > 0.01f) {
                float tr = 242.0f, tg = 82.0f, tb = 48.0f;
                if (v.r > 200) {
                    tr = 255.0f; tg = 244.0f; tb = 186.0f; // hot gold core
                } else if (v.g < 170) {
                    tr = 255.0f; tg = 118.0f; tb = 28.0f;  // inner blaze orange
                }
                rf = lerpf(rf, tr, gAngryMix);
                gf = lerpf(gf, tg, gAngryMix);
                bf = lerpf(bf, tb, gAngryMix);
            }
            if (gFlameUpMix > 0.01f) {
                float tr = 78.0f, tg = 236.0f, tb = 255.0f;
                if (v.r > 200 || v.z >= 14) {
                    tr = 255.0f; tg = 232.0f; tb = 118.0f; // blazing gold tip
                } else if (v.g < 170) {
                    tr = 255.0f; tg = 166.0f; tb = 54.0f;  // warm ember core
                }
                rf = lerpf(rf, tr, gFlameUpMix);
                gf = lerpf(gf, tg, gFlameUpMix);
                bf = lerpf(bf, tb, gFlameUpMix);
            }
            if (gMeltMix > 0.01f) {
                const float dim = lerpf(1.0f, 0.36f + 0.14f * std::sin(t * 7.5f), gMeltMix);
                rf *= dim;
                gf *= dim;
                bf *= dim;
            }
        }

        uint8_t r = clamp_u8(static_cast<int>(rf));
        uint8_t g = clamp_u8(static_cast<int>(gf));
        uint8_t b = clamp_u8(static_cast<int>(bf));

        // Warm-paper matte boost for charcoal body
        if (part == Part::Body || part == Part::EarL || part == Part::EarR ||
            part == Part::HandL || part == Part::HandR || part == Part::FootL || part == Part::FootR) {
            r = clamp_u8(static_cast<int>(r) + 10);
            g = clamp_u8(static_cast<int>(g) + 9);
            b = clamp_u8(static_cast<int>(b) + 7);
        }

        markOutline = (part != Part::HoloKbd);
        const int radius = (part == Part::HoloKbd) ? 2 : 3;
        project(x, y, z, r, g, b, false, radius);
        if (isStretchedEar && (gEarLift > 0.25f || gCuriousMix > 0.25f || gFlameUpMix > 0.25f)) {
            project(x, y, z - 1.2f, r, g, b, false, radius);
        }
        // Fill intermediate voxel step when chest flame stretches tall
        if (isFlameVoxel && flameHeightScale > 1.22f && v.z > 10) {
            project(x, y, z - 1.6f, r, g, b, false, radius);
        }
    }

    // Draw curved-cheek face decals
    drawingBody = false;
    markOutline = false;
    if (c > -0.60f) {
        const int tMs = static_cast<int>(std::fmod(std::max(0.0f, t) * 1000.0f, 3600.0f));
        const bool canBlink = (petState == MokuState::Idle || petState == MokuState::Listening ||
                               petState == MokuState::Working || petState == MokuState::Happy) && !wantPet;
        const bool blink = canBlink && (tMs < 110);
        size_t faceIdx = blink ? static_cast<size_t>(MokuState::Count) : static_cast<size_t>(petState);
        if (wantPet) {
            faceIdx = static_cast<size_t>(MokuState::Happy);
        } else if (wantMelt) {
            faceIdx = static_cast<size_t>(MokuState::Sleeping);
        } else if (wantCry) {
            faceIdx = static_cast<size_t>(MokuState::Sleepy);
        }
        const auto& f = faces[faceIdx];

        const float faceSquashZ = lerpf(lerpf(31.0f, 27.0f, gSleepMix), 26.5f, gMeltMix);
        const float faceVertScale = lerpf(lerpf(0.95f, 0.50f, gSleepMix), 0.45f, gMeltMix);
        constexpr int columns = 22 * faceSamples;
        float cheekX[columns];
        float cheekY[columns];
        bool visible[columns];
        for (int u = 0; u < columns; ++u) {
            const float angle = (u - (columns - 1) * 0.5f) * 0.92f / (faceSamples * 12.4f);
            const float sn = std::sin(angle);
            const float cs = std::cos(angle);
            visible[u] = (c * cs + s * sn > 0.10f);
            cheekX[u] = 12.4f * sn;
            cheekY[u] = 12.4f * cs - 1.5f;
        }
        for (unsigned i = 0; i < f.count; ++i) {
            const auto& tx = f.pixels[i];
            if (tx.u >= columns || !visible[tx.u]) continue;
            const float z = faceSquashZ -
                            ((tx.v + 0.5f) / faceSamples - 0.5f) * faceVertScale / gSquash;
            uint8_t r, g, b;
            unpack_rgb565(tx.color, r, g, b);
            project(cheekX[tx.u], cheekY[tx.u], z, r, g, b, true, 1);
        }

        // Procedural animated speaking mouth (synced to voice_level & speech rhythm)
        if (gSpeakMix > 0.15f && c > 0.05f) {
            const float cadence = 0.5f + 0.5f * std::sin(t * 17.5f) * (0.45f + 0.55f * std::cos(t * 6.3f));
            const float openAmt = std::max(0.18f, std::min(1.0f, (0.28f + voice * 0.72f) * (0.55f + 0.45f * cadence))) * gSpeakMix;
            const float halfAng = 0.12f + 0.08f * openAmt;
            const float mouthH = 0.65f + 2.0f * openAmt;
            const float mouthCz = 19.0f;
            for (int mi = -6; mi <= 6; ++mi) {
                const float frac = mi / 6.0f;
                const float ma = frac * halfAng;
                if (c * std::cos(ma) + s * std::sin(ma) <= 0.12f) continue;
                const float mx = 12.46f * std::sin(ma);
                const float my = 12.46f * std::cos(ma) - 1.5f;
                const float spanZ = mouthH * std::sqrt(std::max(0.0f, 1.0f - frac * frac * 0.78f));
                const int steps = std::max(1, static_cast<int>(std::ceil(spanZ * 1.4f)));
                for (int sj = -steps; sj <= steps; ++sj) {
                    const float zOff = (static_cast<float>(sj) / std::max(1, steps)) * spanZ;
                    const bool isTongue = (sj < 0 && std::fabs(frac) < 0.52f && openAmt > 0.42f);
                    if (isTongue) {
                        project(mx, my, mouthCz + zOff, 240, 126, 118, true, 1, 0.92f * gSpeakMix);
                    } else {
                        project(mx, my, mouthCz + zOff, 26, 28, 34, true, 1, 0.95f * gSpeakMix);
                    }
                }
            }
        }

        // Smoothly blended warm-coral cheek blush spots (blush / hug / petting)
        if (gBlushMix > 0.04f && c > 0.08f) {
            const float blushAngles[2] = { -0.60f, 0.60f };
            for (int bi = 0; bi < 2; ++bi) {
                const float ba = blushAngles[bi];
                if (c * std::cos(ba) + s * std::sin(ba) > 0.18f) {
                    for (int bo = -1; bo <= 1; ++bo) {
                        const float ba2 = ba + bo * 0.08f;
                        const float bx = 12.45f * std::sin(ba2);
                        const float by = 12.45f * std::cos(ba2) - 1.5f;
                        project(bx, by, 23.6f, 240, 126, 118, true, 3, 0.85f * gBlushMix);
                    }
                }
            }
        }

        // Falling pale-blue teardrops below eyes when crying (FX_CRY)
        if (gCryMix > 0.12f && c > 0.05f) {
            const float eyeAngles[2] = { -0.42f, 0.42f };
            for (int ei = 0; ei < 2; ++ei) {
                const float ea = eyeAngles[ei];
                if (c * std::cos(ea) + s * std::sin(ea) <= 0.14f) continue;
                const float tx = 12.52f * std::sin(ea);
                const float ty = 12.52f * std::cos(ea) - 1.5f;
                for (int drop = 0; drop < 2; ++drop) {
                    const float phase = std::fmod(t * 1.15f + ei * 0.35f + drop * 0.5f, 1.0f);
                    const float dz = 22.8f - phase * 7.8f;
                    const float alpha = gCryMix * (phase < 0.85f ? 0.95f : (1.0f - phase) / 0.15f);
                    project(tx, ty, dz, 96, 196, 246, true, 2, alpha);
                    project(tx, ty, dz + 0.9f, 200, 240, 255, true, 1, alpha * 0.85f);
                }
            }
        }
    }

    // Crisp deep-ink silhouette outline (#18191C) around solid body/parts
    for (int y = 1; y < height - 1; ++y) {
        const int row = y * width;
        for (int x = 1; x < width - 1; ++x) {
            const int i = row + x;
            if (gSolidMask[i]) continue;
            if (gSolidMask[i - 1] || gSolidMask[i + 1] || gSolidMask[i - width] || gSolidMask[i + width]) {
                put_px(out_rgb, i, kRimR, kRimG, kRimB);
            }
        }
    }

    // Smoothly faded 3D ambient FX
    markOutline = false;
    auto drawGlyph5x7 = [&](const uint8_t rows[7], int cols, float ox, float oy, float oz, float step,
                            uint8_t gr, uint8_t gg, uint8_t gb, int rad) {
        for (int gy = 0; gy < 7; ++gy) {
            const uint8_t mask = rows[gy];
            for (int gx = 0; gx < cols; ++gx) {
                if (mask & (1 << (cols - 1 - gx))) {
                    project(ox + (gx - (cols - 1) * 0.5f) * step, oy, oz - gy * step, gr, gg, gb, false, rad);
                }
            }
        }
    };
    auto drawHeart = [&](float hx, float hy, float hz, float step, uint8_t hr, uint8_t hg, uint8_t hb, int rad) {
        static constexpr uint8_t kHeart[5] = {
            0b01010,
            0b11111,
            0b11111,
            0b01110,
            0b00100,
        };
        for (int gy = 0; gy < 5; ++gy) {
            for (int gx = 0; gx < 5; ++gx) {
                if (kHeart[gy] & (1 << (4 - gx))) {
                    project(hx + (gx - 2.0f) * step, hy, hz - gy * step, hr, hg, hb, false, rad);
                }
            }
        }
    };

    if (gWaveMix > 0.12f) {
        const int rad = (gWaveMix > 0.55f) ? 2 : 1;
        for (int wave = 0; wave < 2; ++wave) {
            const float phase = std::fmod(t * 2.1f + wave * 0.5f, 1.0f);
            const float radius = 4.2f + phase * (5.2f + voice * 4.4f) * gWaveMix;
            const bool isOuter = (phase > 0.55f);
            const uint8_t wr = isOuter ? 88 : 26;
            const uint8_t wg = isOuter ? 186 : 162;
            const uint8_t wb = isOuter ? 214 : 198;
            for (int deg = -38; deg <= 38; deg += 4) {
                const float a = deg * kDegToRad;
                project(11.6f + radius * std::cos(a), 1.0f, 33.0f + radius * std::sin(a), wr, wg, wb, false, rad);
            }
        }
    }
    if (gDizzyMix > 0.12f) {
        const int radBase = (gDizzyMix > 0.55f) ? 2 : 1;
        for (int n = 0; n < 28; ++n) {
            const float a = n * kTwoPi / 28.0f + age * 2.2f;
            const bool star = (n % 9 == 0);
            project(
                (9.8f * gDizzyMix) * std::cos(a),
                (9.8f * gDizzyMix) * std::sin(a),
                29.0f + 1.9f * std::sin(a + 0.6f),
                star ? 226 : 36,
                star ? 98 : 158,
                star ? 54 : 194,
                false,
                star ? (radBase + 1) : radBase
            );
        }
    }
    if (gSleepMix > 0.45f && gMeltMix < 0.25f) {
        const float phase = std::fmod(age * 0.42f, 1.0f);
        static constexpr int kGlyphZ[4] = { 7, 1, 2, 7 };
        for (int gy = 0; gy < 4; ++gy) {
            for (int gx = 0; gx < 3; ++gx) {
                if (kGlyphZ[gy] & (4 >> gx)) {
                    project(
                        (13.0f + 2.4f * std::sin(phase * kTwoPi) + gx * 1.45f) / spread,
                        2.0f / spread,
                        (14.0f + phase * 16.0f - gy * 1.45f) / gSquash,
                        42, 146, 184,
                        false,
                        2
                    );
                }
            }
        }
    }
    if (gAngryMix > 0.15f) {
        const float pPhase = std::fmod(t * 1.25f, 1.0f);
        const int rad = (gAngryMix > 0.55f) ? 3 : 2;
        for (int n = 0; n < 6; ++n) {
            const float a = n * kTwoPi / 6.0f + 0.3f;
            const float r = (10.5f + 11.5f * std::sin(pPhase * kPi)) * gAngryMix;
            project(
                r * std::cos(a),
                r * std::sin(a),
                12.0f + 15.0f * std::sin(pPhase * kPi),
                (n & 1) ? 226 : 34,
                (n & 1) ? 74 : 38,
                (n & 1) ? 50 : 46,
                false,
                rad
            );
        }
    }

    // 3D floating "?" mark above right side when confused (FX_CONFUSED)
    if (gConfusedMix > 0.15f) {
        static constexpr uint8_t kQMark[7] = {
            0b01110,
            0b10001,
            0b00010,
            0b00100,
            0b00100,
            0b00000,
            0b00100,
        };
        const float bob = 1.4f * std::sin(t * 3.8f);
        const int rad = (gConfusedMix > 0.55f) ? 2 : 1;
        drawGlyph5x7(kQMark, 5, 15.0f, 2.0f, 49.0f + bob, 1.38f * gConfusedMix, 232, 108, 48, rad);
    }

    // 3D glowing lightbulb above head when hinting / gently correcting (FX_HINT)
    if (gHintMix > 0.15f) {
        static constexpr uint8_t kBulb[7] = {
            0b01110,
            0b11111,
            0b11111,
            0b11111,
            0b01110,
            0b00100,
            0b01110,
        };
        const float bob = 1.1f * std::sin(t * 4.2f);
        const float step = 1.28f * gHintMix;
        const int rad = (gHintMix > 0.55f) ? 2 : 1;
        const float topZ = 52.0f + bob;
        for (int gy = 0; gy < 7; ++gy) {
            const bool isBase = (gy >= 5);
            const uint8_t gr = isBase ? 124 : 248;
            const uint8_t gg = isBase ? 112 : 196;
            const uint8_t gb = isBase ? 98 : 48;
            for (int gx = 0; gx < 5; ++gx) {
                if (kBulb[gy] & (1 << (4 - gx))) {
                    project((gx - 2.0f) * step, 2.0f, topZ - gy * step, gr, gg, gb, false, rad);
                }
            }
        }
        // Subtle radiating light rays around the bulb crown (clear of glass)
        const float rayR = (6.4f + 1.2f * std::sin(t * 8.0f)) * gHintMix;
        const float bulbCenterZ = topZ - 2.1f * step;
        for (int k = 0; k < 5; ++k) {
            const float a = (15.0f + k * 37.5f) * kDegToRad;
            project(rayR * std::cos(a), 2.0f, bulbCenterZ + rayR * std::sin(a) * 0.85f, 244, 168, 44, false, rad);
        }
    }

    // 3D "!" exclamation mark when curious / inspecting Omni object (FX_CURIOUS)
    if (gCuriousMix > 0.15f) {
        static constexpr uint8_t kExcl[7] = {
            0b0110,
            0b0110,
            0b0110,
            0b0110,
            0b0000,
            0b0110,
            0b0110,
        };
        const float pop = 2.0f * std::fabs(std::sin(t * 5.2f));
        const int rad = (gCuriousMix > 0.55f) ? 2 : 1;
        const float ox = holdTablet ? 14.5f : 14.8f;
        drawGlyph5x7(kExcl, 4, ox, 2.0f, 48.5f + pop, 1.38f * gCuriousMix, 226, 98, 54, rad);
    }

    // Floating warm-red 3D hearts when hugging or being petted (FX_HUG / FX_PETTING)
    if (gHugMix > 0.15f || gPetMix > 0.15f) {
        const float hMix = std::max(gHugMix, gPetMix);
        const int rad = (hMix > 0.55f) ? 2 : 1;
        const int nHearts = (gPetMix > gHugMix) ? 3 : 2;
        for (int k = 0; k < nHearts; ++k) {
            const float phase = std::fmod(t * 0.72f + k * (1.0f / nHearts), 1.0f);
            const float hx = (k % 2 == 0 ? -13.8f : 13.8f) + 1.8f * std::sin(phase * kTwoPi + k);
            const float hz = 32.0f + phase * 17.0f;
            const bool isPink = (k == 1);
            drawHeart(
                hx,
                3.0f,
                hz,
                1.0f * hMix,
                isPink ? 246 : 228,
                isPink ? 132 : 82,
                isPink ? 142 : 98,
                rad
            );
        }
    }

    // OK confirmation sage-green sparkle check dots (FX_OK_NOD)
    if (gOkNodMix > 0.15f) {
        const float pulse = 0.75f + 0.25f * std::sin(t * 9.0f);
        const int rad = (gOkNodMix > 0.55f) ? 2 : 1;
        static constexpr float kCheck[5][2] = {
            {-2.6f, 0.2f}, {-1.2f, -1.2f}, {0.2f, 0.2f}, {1.6f, 1.6f}, {3.0f, 3.0f}
        };
        for (int i = 0; i < 5; ++i) {
            project(13.0f + kCheck[i][0] * pulse, 2.5f, 41.5f + kCheck[i][1] * pulse, 54, 158, 108, false, rad);
        }
    }

    // Celebratory 3D confetti sparkles for cheer (mood_fx == 1)
    if (gConfettiMix > 0.12f) {
        static constexpr uint8_t kConfetti[4][3] = {
            { 226,  98,  54 },  // flame orange
            {  54, 148, 102 },  // sage green
            {  42, 158, 198 },  // teal cyan
            { 234, 178,  52 },  // warm gold
        };
        const int rad = (gConfettiMix > 0.55f) ? 3 : 2;
        for (int k = 0; k < 10; ++k) {
            const float phase = std::fmod(t * 0.95f + k * 0.1f, 1.0f);
            const float a = k * (kTwoPi / 10.0f) + t * 1.4f;
            const float r = (14.5f + 5.5f * std::sin(phase * kPi)) * gConfettiMix;
            const float z = 12.0f + phase * 28.0f;
            const auto* col = kConfetti[k & 3];
            project(r * std::cos(a), r * std::sin(a), z, col[0], col[1], col[2], false, rad);
        }
    }

    // Blazing cyan-gold spiral embers for streak flame burst (FX_FLAME_UP)
    if (gFlameUpMix > 0.12f) {
        static constexpr uint8_t kEmbers[3][3] = {
            { 255, 214,  74 },  // bright gold
            {  56, 224, 255 },  // soul cyan
            { 242, 110,  46 },  // flame orange
        };
        const int rad = (gFlameUpMix > 0.55f) ? 3 : 2;
        for (int k = 0; k < 12; ++k) {
            const float phase = std::fmod(t * 1.25f + k * (1.0f / 12.0f), 1.0f);
            const float a = k * (kTwoPi / 12.0f) + t * 2.6f;
            const float r = (11.5f + 6.5f * std::sin(phase * kPi)) * gFlameUpMix;
            const float z = 8.0f + phase * 36.0f;
            const auto* col = kEmbers[k % 3];
            project(r * std::cos(a), r * std::sin(a), z, col[0], col[1], col[2], false, rad);
        }
    }
}

}  // extern "C"
