// SPDX-License-Identifier: MIT
// One matched radio per hosted KC. No global references to a private
// object and no second workloop. Only the controller's final free drops
// the factory reference; IONetworkController manages its own retention.
class YwQueueOwner {
    IO80211WorkQueue *queue = nullptr;
    static unsigned occupied;
public:
    IO80211WorkQueue *get() const {
        return __atomic_load_n(&queue, __ATOMIC_ACQUIRE);
    }
    bool create() {
        if (get()) return true;
        unsigned available = 0;
        if (!__atomic_compare_exchange_n(&occupied,&available,1,false,
                                         __ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE))
            return false;
        auto *made = IO80211WorkQueue::workQueue();
        if (!made) {
            __atomic_store_n(&occupied,0,__ATOMIC_RELEASE);
            return false;
        }
        __atomic_store_n(&queue,made,__ATOMIC_RELEASE);
        return true;
    }
    void close() {
        auto *mine = __atomic_exchange_n(&queue,nullptr,__ATOMIC_ACQ_REL);
        if (!mine) return;
        // 26B123 publishes its first factory result without a retain.
        // Neither IOWorkLoop::free nor the subclass destructor clears it.
        if (IO80211WorkQueue::getDefaultWorkQueue()==mine)
            IO80211WorkQueue::setDefaultWorkQueue(nullptr);
        mine->release();
        __atomic_store_n(&occupied,0,__ATOMIC_RELEASE);
    }
};
unsigned YwQueueOwner::occupied = 0;
