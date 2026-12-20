namespace workshop::platform {

// The same class exists once per platform directory: the adapter keeps ONE (the first path).
class ThreadImpl {
public:
    void start() { /* win32 */ }
};

void spawn() {
    ThreadImpl t;
    t.start();
}

}  // namespace workshop::platform
