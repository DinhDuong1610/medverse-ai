import redis

r = redis.Redis(host="localhost", port=6380, db=0)


def check_syn(prefix):
    keys = sorted([k.decode() for k in r.keys(prefix + "*")])
    print(f"\n🔍 Checking synonym keys for prefix: {prefix}")

    if not keys:
        print("❌ NO synonym profile found!")
        return

    print(f"✅ Found {len(keys)} synonym entries.")
    print("📌 Examples:")
    for k in keys[:10]:  # show sample 10
        print("  -", k)


if __name__ == "__main__":
    print("=== CHECK SYNONYM PROFILES IN REDIS ===")

    check_syn("atc:index:syn:")
    check_syn("icd:index:syn:")

    print("\n🎉 Done.")